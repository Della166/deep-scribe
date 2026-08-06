#!/usr/bin/env python3
"""
batch_generate_lessons.py — 并行批量生成课程笔记。

并发跑 DeepSeek V4 Pro，4 路并发（避免触发 rate limit + 网络压力）。
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Reuse the single-shot generator
sys.path.insert(0, str(Path(__file__).parent))
from generate_note import (  # type: ignore
    load_env, parse_srt, parse_ppt, build_user_prompt, call_deepseek, PROMPT_PATH, MODEL,
)


ROOT = Path("/path/to/deep-scribe/AI-Evals-Course")
SRC = Path("Y:/your-course-folder/AI Evals For Engineers & PMs - No.1 Course at Maven")

# All remaining lessons (Lesson 1 already done)
LESSONS = [
    {
        "id": "W1L2",
        "srt": SRC / "Week 1/英文字幕/2. Lesson 2%3a Systematic Error Analysis.srt",
        "ppt": SRC / "Week 1/Lesson 2.pptx",
        "meta": {
            "title": "Systematic Error Analysis",
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "instructors": ["Shreya Shankar", "Hamel Husain"],
            "week": 1, "lesson": 2,
            "video": "Week 1/2. Lesson 2.mp4",
        },
        "output": ROOT / "Week-01/Lesson-02-Systematic-Error-Analysis.md",
    },
    {
        "id": "W2L3",
        "srt": SRC / "Week 2/英文字幕/5. Lesson 3%3a More Error Analysis & Collaborative Evaluation.srt",
        "ppt": SRC / "Week 2/Lesson 3.pptx",
        "meta": {
            "title": "More Error Analysis & Collaborative Evaluation",
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "instructors": ["Shreya Shankar", "Hamel Husain"],
            "week": 2, "lesson": 3,
            "video": "Week 2/5. Lesson 3.mp4",
        },
        "output": ROOT / "Week-02/Lesson-03-Collaborative-Error-Analysis.md",
    },
    {
        "id": "W2L4",
        "srt": SRC / "Week 2/英文字幕/6. Lesson 4%3a Automated Evaluators.srt",
        "ppt": SRC / "Week 2/Lesson 4.pptx",
        "meta": {
            "title": "Automated Evaluators",
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "instructors": ["Shreya Shankar", "Hamel Husain"],
            "week": 2, "lesson": 4,
            "video": "Week 2/6. Lesson 4.mp4",
        },
        "output": ROOT / "Week-02/Lesson-04-Automated-Evaluators.md",
    },
    {
        "id": "W3L5",
        "srt": SRC / "Week 3/英文字幕/11. Lesson 5%3a More Automated Evaluators.srt",
        "ppt": SRC / "Week 3/Lesson 5.pptx",
        "meta": {
            "title": "More Automated Evaluators",
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "instructors": ["Shreya Shankar", "Hamel Husain"],
            "week": 3, "lesson": 5,
            "video": "Week 3/11. Lesson 5.mp4",
        },
        "output": ROOT / "Week-03/Lesson-05-More-Automated-Evaluators.md",
    },
    {
        "id": "W3L6",
        "srt": SRC / "Week 3/英文字幕/12. Lesson 6%3a RAG & Complex Architectures.srt",
        "ppt": SRC / "Week 3/Lesson 6.pptx",
        "meta": {
            "title": "RAG & Complex Architectures",
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "instructors": ["Shreya Shankar", "Hamel Husain"],
            "week": 3, "lesson": 6,
            "video": "Week 3/12. Lesson 6.mp4",
        },
        "output": ROOT / "Week-03/Lesson-06-RAG-and-Complex-Architectures.md",
    },
    {
        "id": "W4L7",
        "srt": SRC / "Week 4/英文字幕/22. Lesson 7%3a Efficient Continuous Human Review Systems.srt",
        "ppt": SRC / "Week 4/Lesson 7.pptx",
        "meta": {
            "title": "Efficient Continuous Human Review Systems",
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "instructors": ["Shreya Shankar", "Hamel Husain"],
            "week": 4, "lesson": 7,
            "video": "Week 4/22. Lesson 7.mp4",
        },
        "output": ROOT / "Week-04/Lesson-07-Continuous-Human-Review.md",
    },
    {
        "id": "W4L8",
        "srt": SRC / "Week 4/英文字幕/23. Lesson 8%3a Cost Optimization.srt",
        "ppt": SRC / "Week 4/Lesson 8.pptx",
        "meta": {
            "title": "Cost Optimization",
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "instructors": ["Shreya Shankar", "Hamel Husain"],
            "week": 4, "lesson": 8,
            "video": "Week 4/23. Lesson 8.mp4",
        },
        "output": ROOT / "Week-04/Lesson-08-Cost-Optimization.md",
    },
]


def process_one(lesson: dict) -> dict:
    """Process one lesson. Returns summary dict."""
    lid = lesson["id"]
    try:
        env = load_env()
        api_key = env["DEEPSEEK_API_KEY"]
        srt_text = parse_srt(Path(lesson["srt"]))
        ppt_text = None
        if lesson.get("ppt") and Path(lesson["ppt"]).exists():
            ppt_text = parse_ppt(Path(lesson["ppt"]))

        system_prompt = PROMPT_PATH.read_text(encoding="utf-8")
        user_prompt = build_user_prompt(srt_text, ppt_text, lesson["meta"])

        t0 = time.time()
        content, usage = call_deepseek(
            api_key=api_key,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=0.5,
            max_tokens=64000,
        )
        elapsed = time.time() - t0

        # Strip markdown fence if present
        if content.startswith("```markdown"):
            content = content[len("```markdown"):].lstrip("\n")
        if content.endswith("```"):
            content = content[:-3].rstrip("\n")

        out_path = Path(lesson["output"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")

        return {
            "id": lid,
            "status": "ok",
            "output": str(out_path),
            "lines": content.count("\n") + 1,
            "chars": len(content),
            "elapsed": round(elapsed, 1),
            "tokens_completion": usage.get("completion_tokens"),
            "tokens_reasoning": usage.get("completion_tokens_details", {}).get("reasoning_tokens"),
        }
    except Exception as e:
        return {"id": lid, "status": "error", "error": str(e)}


def main():
    print(f"=== Batch generating {len(LESSONS)} lessons with 4-way concurrency ===\n")
    t0 = time.time()
    results = []

    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {ex.submit(process_one, l): l["id"] for l in LESSONS}
        for fut in as_completed(futures):
            r = fut.result()
            results.append(r)
            if r["status"] == "ok":
                print(f"  ✅ {r['id']}: {r['lines']} lines, {r['chars']} chars, "
                      f"{r['elapsed']}s (reasoning={r['tokens_reasoning']})")
            else:
                print(f"  ❌ {r['id']}: {r['error']}")

    elapsed = time.time() - t0
    print(f"\n=== Done in {round(elapsed,1)}s ===")
    ok = sum(1 for r in results if r["status"] == "ok")
    err = sum(1 for r in results if r["status"] == "error")
    print(f"  {ok} succeeded, {err} failed")

    # Save batch report
    report = ROOT / "_batch-report-lessons.json"
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  Report: {report}")

    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
