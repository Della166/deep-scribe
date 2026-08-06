#!/usr/bin/env python3
"""
append_summary.py — 给已有笔记追加知识小结表。

并行调 DeepSeek，每份笔记读取内容 → 生成 5-10 行知识小结 → 追加到文末。
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from generate_note import load_env, call_deepseek  # type: ignore

ROOT = Path("/path/to/deep-scribe/AI-Evals-Course")

# All notes that need a summary appended
NOTES = [
    # 8 lessons
    *[
        ("L1", ROOT / "Week-01/Lesson-01-Fundamentals-and-Lifecycle.md"),
        ("L2", ROOT / "Week-01/Lesson-02-Systematic-Error-Analysis.md"),
        ("L3", ROOT / "Week-02/Lesson-03-Collaborative-Error-Analysis.md"),
        ("L4", ROOT / "Week-02/Lesson-04-Automated-Evaluators.md"),
        ("L5", ROOT / "Week-03/Lesson-05-More-Automated-Evaluators.md"),
        ("L6", ROOT / "Week-03/Lesson-06-RAG-and-Complex-Architectures.md"),
        ("L7", ROOT / "Week-04/Lesson-07-Continuous-Human-Review.md"),
        ("L8", ROOT / "Week-04/Lesson-08-Cost-Optimization.md"),
    ],
    # 10 workshops
    *[
        ("HW1&2-BT-P1", ROOT / "Workshops/HW-01-02-Braintrust-Walkthrough/HW-01-02-Braintrust-Part1.md"),
        ("HW1&2-BT-P2", ROOT / "Workshops/HW-HW12-Braintrust-P2/HW12-Braintrust-P2.md"),
        ("HW1&2-Phoenix", ROOT / "Workshops/HW-HW12-Phoenix/HW12-Phoenix.md"),
        ("HW1&2-LangSmith", ROOT / "Workshops/HW-HW12-LangSmith/HW12-LangSmith.md"),
        ("HW3-BT", ROOT / "Workshops/HW-HW3-Braintrust/HW3-Braintrust.md"),
        ("HW3-Phoenix", ROOT / "Workshops/HW-HW3-Phoenix/HW3-Phoenix.md"),
        ("HW4-BT", ROOT / "Workshops/HW-HW4-Braintrust/HW4-Braintrust.md"),
        ("HW4-Phoenix", ROOT / "Workshops/HW-HW4-Phoenix/HW4-Phoenix.md"),
        ("HW5-BT", ROOT / "Workshops/HW-HW5-Braintrust/HW5-Braintrust.md"),
        ("HW5-Phoenix", ROOT / "Workshops/HW-HW5-Phoenix/HW5-Phoenix.md"),
    ],
]

SYSTEM_PROMPT = """你是一位技术笔记总结专家。基于给定的笔记内容，提取核心知识点生成"知识小结"表格。

输出格式（严格遵守）：

```markdown
#### 📊 知识小结

| 知识点 | 核心内容 | 重点/易混淆点 | 难度系数 |
|--------|----------|--------------|----------|
| 概念名 | 一句话定义 | 易错点/重点 | ★★★☆☆ |
```

要求：
- 5-10 行（按内容多少调整）
- **知识点**：具体概念名（不要写"概念 1"这种占位符）
- **核心内容**：一句话讲清是什么
- **重点/易混淆点**：考试常考、容易记错、实际操作容易踩坑的细节
- **难度系数**：1-5 颗星
  - ★★☆☆☆：常识性概念
  - ★★★☆☆：需要理解
  - ★★★★☆：核心难点
  - ★★★★★：反直觉 / 高频踩坑

中文表达，技术术语保留英文原文（如 LLM Judge / RAG / Few-shot / Trace）。

**只输出表格，不要任何前言、解释、总结。**直接以 `#### 📊 知识小结` 开头。"""


def process_one(note_id: str, note_path: Path) -> dict:
    try:
        if not note_path.exists():
            return {"id": note_id, "status": "error", "error": "file not found"}

        content = note_path.read_text(encoding="utf-8")

        # Skip ONLY if has 知识小结 table (difficulty column is the signature)
        if "难度系数" in content:
            return {"id": note_id, "status": "skipped", "reason": "already has summary table"}

        # Truncate content if too long (keep first 15K chars for context)
        excerpt = content[:15000] if len(content) > 15000 else content

        user_prompt = f"""# 笔记内容
{excerpt}

# 任务
基于上面笔记，生成「📊 知识小结」表格。直接输出表格，以 `#### 📊 知识小结` 开头。"""

        env = load_env()
        summary, usage = call_deepseek(
            api_key=env["DEEPSEEK_API_KEY"],
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=0.3,
            max_tokens=2000,
        )

        # Strip code fence if present
        if summary.startswith("```markdown"):
            summary = summary[len("```markdown"):].lstrip("\n")
        if summary.endswith("```"):
            summary = summary[:-3].rstrip("\n")

        # Append to file
        appended = content.rstrip() + "\n\n---\n\n" + summary.strip() + "\n"
        note_path.write_text(appended, encoding="utf-8")

        return {
            "id": note_id,
            "status": "ok",
            "summary_chars": len(summary),
            "tokens": usage.get("completion_tokens"),
        }
    except Exception as e:
        return {"id": note_id, "status": "error", "error": str(e)[:200]}


def main():
    print(f"=== Appending 知识小结 to {len(NOTES)} notes (4-way parallel) ===\n")
    t0 = time.time()
    results = []

    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {ex.submit(process_one, nid, np): nid for nid, np in NOTES}
        for fut in as_completed(futures):
            r = fut.result()
            results.append(r)
            icon = "✅" if r["status"] == "ok" else ("⏭️" if r["status"] == "skipped" else "❌")
            extra = ""
            if r["status"] == "ok":
                extra = f" ({r['summary_chars']} chars, {r['tokens']} tokens)"
            elif r["status"] == "error":
                extra = f" ({r.get('error', '')[:80]})"
            print(f"  {icon} {r['id']}{extra}")

    elapsed = time.time() - t0
    ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    err = sum(1 for r in results if r["status"] == "error")
    print(f"\n=== Done in {round(elapsed,1)}s ===")
    print(f"  ✅ {ok} appended  ⏭️ {skipped} skipped  ❌ {err} failed")

    report = ROOT / "_append-summary-report.json"
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
