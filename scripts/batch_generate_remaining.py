#!/usr/bin/env python3
"""
batch_generate_remaining.py — 处理剩下 22 个视频（客座讲座 + Office Hours）。

Office Hours 优先级低，单独分组；客座讲座先跑。
4 路并行 + 知识小结自动追加。
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from generate_note import (  # type: ignore
    load_env, parse_srt, build_user_prompt, call_deepseek, PROMPT_PATH, MODEL,
)

ROOT = Path("/path/to/deep-scribe/AI-Evals-Course")
SRC = Path("Y:/your-course-folder/AI Evals For Engineers & PMs - No.1 Course at Maven")


def srt(week: int, name: str) -> Path:
    """Helper: build SRT path for English subs."""
    return SRC / f"Week {week}/英文字幕/{name}.srt"


# 22 remaining videos (priority: guest lectures first, office hours last)
VIDEOS = [
    # === Guest lectures (high priority, 14 videos) ===
    {
        "id": "W1-Braintrust-Tut",
        "week": 1, "presenter": "Wayde Gilliam",
        "srt": srt(1, "3. Braintrust Tutorial w Wayde Gilliam"),
        "title": "Braintrust Tutorial with Wayde Gilliam",
        "category": "tutorial",
        "output": ROOT / "Week-01/G1-Braintrust-Tutorial-Wayde-Gilliam.md",
    },
    {
        "id": "W2-Charles-Frye",
        "week": 2, "presenter": "Charles Frye",
        "srt": srt(2, "7. Taming diffusion QR codes with evals and inference-time scaling w Charles Frye"),
        "title": "Taming Diffusion QR Codes with Evals and Inference-Time Scaling",
        "category": "guest",
        "output": ROOT / "Week-02/G2-Charles-Frye-Diffusion-QR-Evals.md",
    },
    {
        "id": "W2-Skylar-Payne",
        "week": 2, "presenter": "Skylar Payne",
        "srt": srt(2, "8. 10x Your RAG Evaluation by Avoiding these Pitfalls w Skylar Payne"),
        "title": "10x Your RAG Evaluation by Avoiding these Pitfalls",
        "category": "guest",
        "output": ROOT / "Week-02/G3-Skylar-Payne-RAG-Pitfalls.md",
    },
    {
        "id": "W3-Leonard-Tang",
        "week": 3, "presenter": "Leonard Tang",
        "srt": srt(3, "13. Scaling Inference-Time Compute for Better LLM Judges w Leonard Tang"),
        "title": "Scaling Inference-Time Compute for Better LLM Judges",
        "category": "guest",
        "output": ROOT / "Week-03/G4-Leonard-Tang-Inference-Scaling.md",
    },
    {
        "id": "W3-Isaac-Flath",
        "week": 3, "presenter": "Isaac Flath",
        "srt": srt(3, "14. Building custom eval tools with coding agents w Isaac Flath"),
        "title": "Building Custom Eval Tools with Coding Agents",
        "category": "guest",
        "output": ROOT / "Week-03/G5-Isaac-Flath-Custom-Eval-Tools.md",
    },
    {
        "id": "W3-David-Karam",
        "week": 3, "presenter": "David Karam",
        "srt": srt(3, "15. From Vibe Checks to Evals to Feedback Loops - Case Studies in Al System Maturities w David Karam"),
        "title": "From Vibe Checks to Evals to Feedback Loops",
        "category": "guest",
        "output": ROOT / "Week-03/G6-David-Karam-Vibe-Checks-To-Evals.md",
    },
    {
        "id": "W3-Udi-Menkes",
        "week": 3, "presenter": "Udi Menkes",
        "srt": srt(3, "16. A Playbook For Building Al Agents You Can Trust w Udi Menkes"),
        "title": "A Playbook For Building AI Agents You Can Trust",
        "category": "guest",
        "output": ROOT / "Week-03/G7-Udi-Menkes-AI-Agents-Playbook.md",
    },
    {
        "id": "W3-Chris-Lovejoy",
        "week": 3, "presenter": "Dr Chris Lovejoy",
        "srt": srt(3, "17. Al Evals in Vertical Industries (such as healthcare, finance and law) w Dr Chris Lovejoy"),
        "title": "AI Evals in Vertical Industries (Healthcare/Finance/Law)",
        "category": "guest",
        "output": ROOT / "Week-03/G8-Chris-Lovejoy-Vertical-Industry-Evals.md",
    },
    {
        "id": "W3-Mikyo-King",
        "week": 3, "presenter": "Mikyo King",
        "srt": srt(3, "18. Arize Phoenix tutorial W Mikyo King"),
        "title": "Arize Phoenix Tutorial with Mikyo King",
        "category": "tutorial",
        "output": ROOT / "Week-03/G9-Mikyo-King-Phoenix-Tutorial.md",
    },
    {
        "id": "W4-SallyAnn",
        "week": 4, "presenter": "SallyAnn DeLucia",
        "srt": srt(4, "24. Techniques for evaluating agents w SallyAnn DeLucia (Arize)"),
        "title": "Techniques for Evaluating Agents",
        "category": "guest",
        "output": ROOT / "Week-04/G10-SallyAnn-DeLucia-Agent-Evals.md",
    },
    {
        "id": "W4-Harrison-Chase",
        "week": 4, "presenter": "Harrison Chase",
        "srt": srt(4, "25. LangSmith Tutorial w Harrison Chase"),
        "title": "LangSmith Tutorial with Harrison Chase",
        "category": "tutorial",
        "output": ROOT / "Week-04/G11-Harrison-Chase-LangSmith-Tutorial.md",
    },
    {
        "id": "W4-Teresa-Torres",
        "week": 4, "presenter": "Teresa Torres",
        "srt": srt(4, "26. From Noob to 5 Automated Evals in 4 Weeks (as a PM) w Teresa Torres"),
        "title": "From Noob to 5 Automated Evals in 4 Weeks (as a PM)",
        "category": "guest",
        "output": ROOT / "Week-04/G12-Teresa-Torres-Noob-To-Evals.md",
    },
    {
        "id": "W4-Jeremy-Howard",
        "week": 4, "presenter": "Jeremy Howard & Johno Whitaker",
        "srt": srt(4, "27. Solvelt%3a The Thinking Developer's Environment w Jeremy Howard & Johno Whitaker"),
        "title": "Solvelt: The Thinking Developer's Environment",
        "category": "guest",
        "output": ROOT / "Week-04/G13-Jeremy-Howard-Solvelt.md",
    },
    {
        "id": "W4-Robert-Ta",
        "week": 4, "presenter": "Robert Ta",
        "srt": srt(4, "28. Testing Real Al Products LIVE w  Robert Ta"),
        "title": "Testing Real AI Products LIVE",
        "category": "guest",
        "output": ROOT / "Week-04/G14-Robert-Ta-Testing-Real-AI.md",
    },
    {
        "id": "W4-Omar-Khattab",
        "week": 4, "presenter": "Omar Khattab",
        "srt": srt(4, "29. Fireside Chat with DSP Creator w  Omar Khattab"),
        "title": "Fireside Chat with DSP Creator (Omar Khattab)",
        "category": "guest",
        "output": ROOT / "Week-04/G15-Omar-Khattab-DSP-Fireside.md",
    },
    # === Office Hours (lower priority, 7 videos) ===
    {
        "id": "W1-OH",
        "week": 1, "presenter": "Shreya & Hamel",
        "srt": srt(1, "4. Optional%3a Office Hours"),
        "title": "Week 1 Office Hours",
        "category": "office-hours",
        "output": ROOT / "Week-01/OH1-Week1-Office-Hours.md",
    },
    {
        "id": "W2-OH-9",
        "week": 2, "presenter": "Shreya & Hamel",
        "srt": srt(2, "9. Optional%3a Office Hours"),
        "title": "Week 2 Office Hours (Session 1)",
        "category": "office-hours",
        "output": ROOT / "Week-02/OH2-Week2-Office-Hours-1.md",
    },
    {
        "id": "W2-OH-10",
        "week": 2, "presenter": "Shreya & Hamel",
        "srt": srt(2, "10. Optional%3a Office Hours"),
        "title": "Week 2 Office Hours (Session 2)",
        "category": "office-hours",
        "output": ROOT / "Week-02/OH3-Week2-Office-Hours-2.md",
    },
    {
        "id": "W3-OH-19",
        "week": 3, "presenter": "Shreya & Hamel",
        "srt": srt(3, "19. Optional%3a Office Hours"),
        "title": "Week 3 Office Hours (Session 1)",
        "category": "office-hours",
        "output": ROOT / "Week-03/OH4-Week3-Office-Hours-1.md",
    },
    {
        "id": "W3-OH-20",
        "week": 3, "presenter": "Shreya & Hamel",
        "srt": srt(3, "20. Optional%3a Office Hours"),
        "title": "Week 3 Office Hours (Session 2)",
        "category": "office-hours",
        "output": ROOT / "Week-03/OH5-Week3-Office-Hours-2.md",
    },
    {
        "id": "W3-OH-21",
        "week": 3, "presenter": "Shreya & Hamel",
        "srt": srt(3, "21. Optional%3a Office Hours"),
        "title": "Week 3 Office Hours (Session 3)",
        "category": "office-hours",
        "output": ROOT / "Week-03/OH6-Week3-Office-Hours-3.md",
    },
    {
        "id": "W4-OH-30",
        "week": 4, "presenter": "Shreya & Hamel",
        "srt": srt(4, "30. Optional%3a Office Hours"),
        "title": "Week 4 Office Hours",
        "category": "office-hours",
        "output": ROOT / "Week-04/OH7-Week4-Office-Hours.md",
    },
    {
        "id": "W4-OH-31",
        "week": 4, "presenter": "Shreya & Hamel",
        "srt": srt(4, "31. Optional%3a Office Hours (Bonus)"),
        "title": "Week 4 Office Hours (Bonus)",
        "category": "office-hours",
        "output": ROOT / "Week-04/OH8-Week4-Office-Hours-Bonus.md",
    },
]


def process_one(v: dict) -> dict:
    try:
        env = load_env()
        srt_text = parse_srt(Path(v["srt"]))
        meta = {
            "title": v["title"],
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "presenter": v["presenter"],
            "week": v["week"],
            "type": v["category"],
            "video": str(v["srt"]).replace("\\", "/").split("/")[-1].replace(".srt", ".mp4"),
        }
        system_prompt = PROMPT_PATH.read_text(encoding="utf-8")
        user_prompt = build_user_prompt(srt_text, None, meta)

        t0 = time.time()
        content, usage = call_deepseek(
            api_key=env["DEEPSEEK_API_KEY"],
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=0.5,
            max_tokens=64000,
        )
        elapsed = time.time() - t0

        if content.startswith("```markdown"):
            content = content[len("```markdown"):].lstrip("\n")
        if content.endswith("```"):
            content = content[:-3].rstrip("\n")

        out = Path(v["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content, encoding="utf-8")
        return {
            "id": v["id"], "status": "ok",
            "lines": content.count("\n") + 1,
            "chars": len(content),
            "elapsed": round(elapsed, 1),
            "tokens": usage.get("completion_tokens"),
            "reasoning": usage.get("completion_tokens_details", {}).get("reasoning_tokens"),
        }
    except Exception as e:
        return {"id": v["id"], "status": "error", "error": str(e)[:200]}


def main():
    print(f"=== Batch processing {len(VIDEOS)} remaining videos (4-way parallel) ===\n")
    t0 = time.time()
    results = []

    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {ex.submit(process_one, v): v["id"] for v in VIDEOS}
        for fut in as_completed(futures):
            r = fut.result()
            results.append(r)
            if r["status"] == "ok":
                print(f"  ✅ {r['id']}: {r['lines']} lines, {r['chars']} chars, {r['elapsed']}s")
            else:
                print(f"  ❌ {r['id']}: {r.get('error','')[:100]}")

    elapsed = time.time() - t0
    ok = sum(1 for r in results if r["status"] == "ok")
    err = sum(1 for r in results if r["status"] == "error")
    print(f"\n=== Done in {round(elapsed/60,1)} min ===")
    print(f"  {ok} ok, {err} failed")

    report = ROOT / "_batch-remaining-report.json"
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Report: {report}")
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
