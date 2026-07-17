"""
Stage 8.6 人可读视图：ExamPackHtmlRenderer。

把 assessment_exam_pack_readable.json（Tier 2，摊平+编号后的 JSON）
渲染成一份自包含的静态 HTML（assessment_exam_pack.html）——内嵌 CSS/JS，
双击打开浏览器即可读、可按等级导航，不需要额外服务器或构建步骤。

只做模板填充，不重新生成内容、不调 LLM。数据以 <script type="application/
json"> 内嵌，JS 在浏览器端渲染 DOM。
"""

from __future__ import annotations

import json
from typing import Any

_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>{document_id} 试卷预览</title>
<style>
  :root {{
    --bg: #eef2f5; --surface: #ffffff; --surface-2: #f6f8fa; --text: #16222c;
    --text-2: #5c6b78; --text-3: #8a97a1; --accent: #2f5d82; --accent-soft: #dce8ef;
    --accent-strong: #1d4462; --border: #d8dfe5; --warn: #a9750f; --warn-soft: #f5e9d3;
    --shadow: 0 1px 2px rgba(22,34,44,.06), 0 4px 16px rgba(22,34,44,.06);
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #0f151b; --surface: #161e26; --surface-2: #1b232c; --text: #e7edf2;
      --text-2: #97a6b1; --text-3: #6c7a86; --accent: #74add0; --accent-soft: #1f2e3a;
      --accent-strong: #a4cbe6; --border: #263340; --warn: #d7a325; --warn-soft: #2e2612;
      --shadow: 0 1px 2px rgba(0,0,0,.3), 0 4px 20px rgba(0,0,0,.35);
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", "Microsoft YaHei", sans-serif;
    color: var(--text); background: var(--bg); line-height: 1.55;
  }}
  .mono {{ font-family: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }}
  .root {{ display: flex; min-height: 100vh; }}
  .rail {{
    width: 260px; flex: none; background: var(--surface); border-right: 1px solid var(--border);
    height: 100vh; position: sticky; top: 0; overflow-y: auto; padding: 20px 0 40px;
  }}
  .rail-head {{ padding: 0 18px 16px; border-bottom: 1px solid var(--border); margin-bottom: 12px; }}
  .rail-doc {{ font-size: 11px; letter-spacing: .06em; text-transform: uppercase; color: var(--text-3); margin: 0 0 4px; }}
  .rail-title {{ font-size: 16px; font-weight: 700; margin: 0; }}
  .level-list {{ list-style: none; margin: 0; padding: 0 10px; display: flex; flex-direction: column; gap: 2px; }}
  .level-btn {{
    display: flex; align-items: baseline; gap: 8px; width: 100%; text-align: left;
    padding: 8px 10px; border-radius: 8px; border: none; background: transparent; cursor: pointer;
    color: var(--text-2); font-size: 13px;
  }}
  .level-btn:hover {{ background: var(--surface-2); }}
  .level-btn.active {{ background: var(--accent-soft); color: var(--accent-strong); font-weight: 700; }}
  .level-btn .cnt {{ margin-left: auto; font-family: ui-monospace, Consolas, monospace; font-size: 11px; color: var(--text-3); }}
  .main {{ flex: 1; min-width: 0; padding: 36px 44px 80px; max-width: 880px; }}
  .level-badge {{
    display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px;
    background: var(--accent-soft); color: var(--accent-strong); font-size: 12px; font-weight: 700; margin-bottom: 10px;
  }}
  h1 {{ font-size: 24px; margin: 0 0 20px; }}
  .card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 16px 20px; margin-bottom: 14px; box-shadow: var(--shadow);
  }}
  .card-head {{ display: flex; gap: 10px; align-items: baseline; margin-bottom: 4px; }}
  .ref {{ font-family: ui-monospace, Consolas, monospace; font-size: 12px; color: var(--accent); font-weight: 700; flex: none; }}
  .path {{ font-size: 11px; color: var(--text-3); }}
  .q-text {{ font-size: 14.5px; font-weight: 600; margin: 6px 0 10px; }}
  .q-text.warn {{ color: var(--warn); }}
  .opt-list {{ list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }}
  .opt-item {{ display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--text-2); }}
  .opt-dot {{ width: 12px; height: 12px; border-radius: 50%; border: 1.5px solid var(--border); flex: none; }}
  .empty-hint {{ color: var(--text-3); font-size: 13px; padding: 40px 0; text-align: center; }}
</style>
</head>
<body>
<div class="root">
  <nav class="rail">
    <div class="rail-head">
      <p class="rail-doc mono">{document_id}</p>
      <p class="rail-title">试卷预览</p>
    </div>
    <ul class="level-list" id="level-list"></ul>
  </nav>
  <main class="main">
    <span class="level-badge" id="level-badge">—</span>
    <h1 id="level-title">—</h1>
    <div id="content"></div>
  </main>
</div>
<script id="exam-data" type="application/json">{data_json}</script>
<script>
(function () {{
  var data = JSON.parse(document.getElementById('exam-data').textContent);
  var levelListEl = document.getElementById('level-list');
  var contentEl = document.getElementById('content');
  var badgeEl = document.getElementById('level-badge');
  var titleEl = document.getElementById('level-title');

  function renderOptions(options) {{
    var ul = document.createElement('ul');
    ul.className = 'opt-list';
    options.forEach(function (label) {{
      var li = document.createElement('li');
      li.className = 'opt-item';
      var dot = document.createElement('span');
      dot.className = 'opt-dot';
      li.appendChild(dot);
      var span = document.createElement('span');
      span.textContent = label;
      li.appendChild(span);
      ul.appendChild(li);
    }});
    return ul;
  }}

  function renderQuestionCard(q) {{
    var card = document.createElement('div');
    card.className = 'card';
    var head = document.createElement('div');
    head.className = 'card-head';
    var ref = document.createElement('span');
    ref.className = 'ref mono';
    ref.textContent = q.ref;
    head.appendChild(ref);
    var path = document.createElement('span');
    path.className = 'path';
    path.textContent = q.path;
    head.appendChild(path);
    card.appendChild(head);

    var text = document.createElement('p');
    text.className = 'q-text' + (q.needs_review ? ' warn' : '');
    text.textContent = q.question;
    card.appendChild(text);

    if (q.options && q.options.length) {{
      card.appendChild(renderOptions(q.options));
    }}
    return card;
  }}

  function renderLevel(index) {{
    var level = data.levels[index];
    badgeEl.textContent = '等级 ' + level.level + ' / ' + data.levels.length;
    titleEl.textContent = level.level_label;
    contentEl.innerHTML = '';
    if (!level.questions.length) {{
      var empty = document.createElement('p');
      empty.className = 'empty-hint';
      empty.textContent = '本等级没有题目。';
      contentEl.appendChild(empty);
    }} else {{
      level.questions.forEach(function (q) {{ contentEl.appendChild(renderQuestionCard(q)); }});
    }}
    Array.prototype.forEach.call(levelListEl.children, function (li, i) {{
      li.querySelector('button').classList.toggle('active', i === index);
    }});
    window.scrollTo({{ top: 0, behavior: 'instant' }});
  }}

  data.levels.forEach(function (level, i) {{
    var li = document.createElement('li');
    var btn = document.createElement('button');
    btn.className = 'level-btn';
    btn.type = 'button';
    var num = document.createElement('span');
    num.className = 'mono';
    num.textContent = 'L' + level.level;
    btn.appendChild(num);
    var label = document.createElement('span');
    label.textContent = level.level_label;
    btn.appendChild(label);
    var cnt = document.createElement('span');
    cnt.className = 'cnt';
    cnt.textContent = level.questions.length;
    btn.appendChild(cnt);
    btn.addEventListener('click', function () {{ renderLevel(i); }});
    li.appendChild(btn);
    levelListEl.appendChild(li);
  }});

  if (data.foundation_questions && data.foundation_questions.length) {{
    var li = document.createElement('li');
    var btn = document.createElement('button');
    btn.className = 'level-btn';
    btn.type = 'button';
    btn.textContent = '数字化基础指标 (' + data.foundation_questions.length + ')';
    btn.addEventListener('click', function () {{
      badgeEl.textContent = '基础指标';
      titleEl.textContent = '数字化基础、管理及成效';
      contentEl.innerHTML = '';
      data.foundation_questions.forEach(function (q) {{ contentEl.appendChild(renderQuestionCard(q)); }});
      Array.prototype.forEach.call(levelListEl.children, function (item) {{
        item.querySelector('button').classList.remove('active');
      }});
      btn.classList.add('active');
      window.scrollTo({{ top: 0, behavior: 'instant' }});
    }});
    li.appendChild(btn);
    levelListEl.appendChild(li);
  }}

  if (data.levels.length) {{ renderLevel(0); }}
}})();
</script>
</body>
</html>
"""


class ExamPackHtmlRenderer:
    """Render a readable exam pack into a self-contained static HTML page."""

    def render(self, readable_exam_pack: dict[str, Any]) -> str:
        document_id = (readable_exam_pack.get("meta") or {}).get("document_id", "")
        data_json = json.dumps(readable_exam_pack, ensure_ascii=False).replace("</", "<\\/")
        return _HTML_TEMPLATE.format(document_id=document_id, data_json=data_json)
