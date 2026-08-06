#!/usr/bin/env python3
"""
extract_all_frames.py — 给所有课程视频抽关键帧并嵌入笔记。

针对每个视频：
1. 调 /watch 抽 20-30 关键帧（balanced + max-frames=30）
2. 帧复制到 vault 的 assets 目录
3. 生成 frame manifest（时间戳 + 路径）
4. 调 DeepSeek：读现有笔记 + 帧清单 → 在合适位置插入帧

跳过：已经有截图的 workshop 笔记（10 份）。
处理：8 lesson + 15 客座 + 8 office hours = 31 个视频。

抽帧是 ffmpeg/IO 密集，单线程跑（避免 Y: 盘 IO 竞争）。
DeepSeek 插入是 API 密集，4 路并行。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from generate_note import load_env, call_deepseek  # type: ignore

ROOT = Path("/path/to/deep-scribe/AI-Evals-Course")
SRC = Path("Y:/your-course-folder/AI Evals For Engineers & PMs - No.1 Course at Maven")
SKILL_DIR = "C:/Users/YOUR_USERNAME/.claude/plugins/cache/claude-video/watch/0.2.0/skills/watch"

# All videos that need frame extraction (lessons + guests + office hours)
VIDEOS = [
    # Week 1
    {"id": "L1", "video": SRC/"Week 1/1. Lesson 1%3a Fundamentals & Lifecycle LLM Application Evaluation.mp4",
     "note": ROOT/"Week-01/Lesson-01-Fundamentals-and-Lifecycle.md"},
    {"id": "L2", "video": SRC/"Week 1/2. Lesson 2%3a Systematic Error Analysis.mp4",
     "note": ROOT/"Week-01/Lesson-02-Systematic-Error-Analysis.md"},
    {"id": "G1", "video": SRC/"Week 1/3. Braintrust Tutorial w Wayde Gilliam.mp4",
     "note": ROOT/"Week-01/G1-Braintrust-Tutorial-Wayde-Gilliam.md"},
    {"id": "OH1", "video": SRC/"Week 1/4. Optional%3a Office Hours.mp4",
     "note": ROOT/"Week-01/OH1-Week1-Office-Hours.md"},
    # Week 2
    {"id": "L3", "video": SRC/"Week 2/5. Lesson 3%3a More Error Analysis & Collaborative Evaluation.mp4",
     "note": ROOT/"Week-02/Lesson-03-Collaborative-Error-Analysis.md"},
    {"id": "L4", "video": SRC/"Week 2/6. Lesson 4%3a Automated Evaluators.mp4",
     "note": ROOT/"Week-02/Lesson-04-Automated-Evaluators.md"},
    {"id": "G2", "video": SRC/"Week 2/7. Taming diffusion QR codes with evals and inference-time scaling w Charles Frye.mp4",
     "note": ROOT/"Week-02/G2-Charles-Frye-Diffusion-QR-Evals.md"},
    {"id": "G3", "video": SRC/"Week 2/8. 10x Your RAG Evaluation by Avoiding these Pitfalls w Skylar Payne.mp4",
     "note": ROOT/"Week-02/G3-Skylar-Payne-RAG-Pitfalls.md"},
    {"id": "OH2", "video": SRC/"Week 2/9. Optional%3a Office Hours.mp4",
     "note": ROOT/"Week-02/OH2-Week2-Office-Hours-1.md"},
    {"id": "OH3", "video": SRC/"Week 2/10. Optional%3a Office Hours.mp4",
     "note": ROOT/"Week-02/OH3-Week2-Office-Hours-2.md"},
    # Week 3
    {"id": "L5", "video": SRC/"Week 3/11. Lesson 5%3a More Automated Evaluators.mp4",
     "note": ROOT/"Week-03/Lesson-05-More-Automated-Evaluators.md"},
    {"id": "L6", "video": SRC/"Week 3/12. Lesson 6%3a RAG & Complex Architectures.mp4",
     "note": ROOT/"Week-03/Lesson-06-RAG-and-Complex-Architectures.md"},
    {"id": "G4", "video": SRC/"Week 3/13. Scaling Inference-Time Compute for Better LLM Judges w Leonard Tang.mp4",
     "note": ROOT/"Week-03/G4-Leonard-Tang-Inference-Scaling.md"},
    {"id": "G5", "video": SRC/"Week 3/14. Building custom eval tools with coding agents w Isaac Flath.mp4",
     "note": ROOT/"Week-03/G5-Isaac-Flath-Custom-Eval-Tools.md"},
    {"id": "G6", "video": SRC/"Week 3/15. From Vibe Checks to Evals to Feedback Loops - Case Studies in Al System Maturities w David Karam.mp4",
     "note": ROOT/"Week-03/G6-David-Karam-Vibe-Checks-To-Evals.md"},
    {"id": "G7", "video": SRC/"Week 3/16. A Playbook For Building Al Agents You Can Trust w Udi Menkes.mp4",
     "note": ROOT/"Week-03/G7-Udi-Menkes-AI-Agents-Playbook.md"},
    {"id": "G8", "video": SRC/"Week 3/17. Al Evals in Vertical Industries (such as healthcare, finance and law) w Dr Chris Lovejoy.mp4",
     "note": ROOT/"Week-03/G8-Chris-Lovejoy-Vertical-Industry-Evals.md"},
    {"id": "G9", "video": SRC/"Week 3/18. Arize Phoenix tutorial W Mikyo King.mp4",
     "note": ROOT/"Week-03/G9-Mikyo-King-Phoenix-Tutorial.md"},
    {"id": "OH4", "video": SRC/"Week 3/19. Optional%3a Office Hours.mp4",
     "note": ROOT/"Week-03/OH4-Week3-Office-Hours-1.md"},
    {"id": "OH5", "video": SRC/"Week 3/20. Optional%3a Office Hours.mp4",
     "note": ROOT/"Week-03/OH5-Week3-Office-Hours-2.md"},
    {"id": "OH6", "video": SRC/"Week 3/21. Optional%3a Office Hours.mp4",
     "note": ROOT/"Week-03/OH6-Week3-Office-Hours-3.md"},
    # Week 4
    {"id": "L7", "video": SRC/"Week 4/22. Lesson 7%3a Efficient Continuous Human Review Systems.mp4",
     "note": ROOT/"Week-04/Lesson-07-Continuous-Human-Review.md"},
    {"id": "L8", "video": SRC/"Week 4/23. Lesson 8%3a Cost Optimization.mp4",
     "note": ROOT/"Week-04/Lesson-08-Cost-Optimization.md"},
    {"id": "G10", "video": SRC/"Week 4/24. Techniques for evaluating agents w SallyAnn DeLucia (Arize).mp4",
     "note": ROOT/"Week-04/G10-SallyAnn-DeLucia-Agent-Evals.md"},
    {"id": "G11", "video": SRC/"Week 4/25. LangSmith Tutorial w Harrison Chase.mp4",
     "note": ROOT/"Week-04/G11-Harrison-Chase-LangSmith-Tutorial.md"},
    {"id": "G12", "video": SRC/"Week 4/26. From Noob to 5 Automated Evals in 4 Weeks (as a PM) w Teresa Torres.mp4",
     "note": ROOT/"Week-04/G12-Teresa-Torres-Noob-To-Evals.md"},
    {"id": "G13", "video": SRC/"Week 4/27. Solvelt%3a The Thinking Developer's Environment w Jeremy Howard & Johno Whitaker.mp4",
     "note": ROOT/"Week-04/G13-Jeremy-Howard-Solvelt.md"},
    {"id": "G14", "video": SRC/"Week 4/28. Testing Real Al Products LIVE w  Robert Ta.mp4",
     "note": ROOT/"Week-04/G14-Robert-Ta-Testing-Real-AI.md"},
    {"id": "G15", "video": SRC/"Week 4/29. Fireside Chat with DSP Creator w  Omar Khattab.mp4",
     "note": ROOT/"Week-04/G15-Omar-Khattab-DSP-Fireside.md"},
    {"id": "OH7", "video": SRC/"Week 4/30. Optional%3a Office Hours.mp4",
     "note": ROOT/"Week-04/OH7-Week4-Office-Hours.md"},
    {"id": "OH8", "video": SRC/"Week 4/31. Optional%3a Office Hours (Bonus).mp4",
     "note": ROOT/"Week-04/OH8-Week4-Office-Hours-Bonus.md"},
]


def run_watch_extract(video_path: Path, work_dir: Path, max_frames: int = 25) -> tuple[list[dict], Path]:
    """Extract frames using /watch."""
    work_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "python", f"{SKILL_DIR}/scripts/watch.py", str(video_path),
        "--detail", "balanced",
        "--max-frames", str(max_frames),
        "--no-whisper",
        "--out-dir", str(work_dir),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=900, encoding="utf-8")
    if result.returncode != 0:
        return [], work_dir

    frames_dir = work_dir / "frames"
    if not frames_dir.exists():
        return [], work_dir

    # Parse frame timestamps from watch output
    frame_info = []
    for line in result.stdout.split("\n"):
        m = re.search(r"frames[/\\](frame_\d+\.jpg).*\(t=(\d+:\d+)", line)
        if m:
            frame_info.append({"file": m.group(1), "timestamp": m.group(2)})

    return frame_info, work_dir


def insert_frames_into_note(note_path: Path, frames: list[dict], assets_dir: Path) -> dict:
    """Use DeepSeek to insert frame references into the existing note at appropriate positions."""
    if not frames:
        return {"status": "error", "error": "no frames"}

    content = note_path.read_text(encoding="utf-8")

    # Skip if already has frame embeds
    if "![frame_" in content or "![视频截图" in content:
        return {"status": "skipped", "reason": "already has frame embeds"}

    env = load_env()

    # Build frame manifest
    manifest_lines = ["| 文件名 | 时间戳 | 嵌入路径 |",
                      "|--------|--------|---------|"]
    for f in frames:
        manifest_lines.append(f"| {f['file']} | [{f['timestamp']}] | `assets/{f['file']}` |")
    manifest = "\n".join(manifest_lines)

    system_prompt = """你是 Obsidian 笔记编辑专家。任务：把视频截图**精准插入**已有笔记的合适位置。

## 规则

1. **时间戳对齐**：每张截图的时间戳 `[MM:SS]` 必须匹配笔记里相同或最近的时间戳位置
2. **截图位置**：插入到对应时间戳段落**之后**，单独一行
3. **嵌入语法**：`![描述](assets/frame_XXXX.jpg)`
4. **alt 描述**：根据截图时间戳和上下文，写一句具体描述（如"Braintrust 创建数据集界面"），不要写"截图 1"
5. **保留所有原内容**：frontmatter、标题、段落、表格、列表、其他图片——全部保留
6. **不修改原文**：除了插入截图，不要改任何文字
7. **如果找不到对应时间戳**：把截图放在最相关的章节末尾

## 输出
直接输出完整修改后的笔记 markdown（从 frontmatter 到文末），不要前后缀解释。"""

    user_prompt = f"""# 任务
基于下面笔记和截图清单，把每张截图插入到合适位置。

# 截图清单
{manifest}

# 原笔记
{content}

# 输出
直接输出完整修改后的笔记 markdown。"""

    new_content, usage = call_deepseek(
        api_key=env["DEEPSEEK_API_KEY"],
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=0.2,
        max_tokens=40000,
    )

    if new_content.startswith("```markdown"):
        new_content = new_content[len("```markdown"):].lstrip("\n")
    if new_content.endswith("```"):
        new_content = new_content[:-3].rstrip("\n")

    # Safety check
    if len(new_content) < len(content) * 0.85:
        return {"status": "error", "error": f"content shrunk: {len(new_content)} vs {len(content)}"}

    # Count inserted frames
    inserted = new_content.count("![") - content.count("![")
    if inserted < len(frames) * 0.5:
        return {"status": "error", "error": f"only {inserted} frames inserted (expected {len(frames)})"}

    # Backup
    backup = note_path.with_suffix(".pre-frames.md")
    if not backup.exists():
        backup.write_text(content, encoding="utf-8")

    note_path.write_text(new_content, encoding="utf-8")
    return {
        "status": "ok",
        "frames_inserted": inserted,
        "old_chars": len(content), "new_chars": len(new_content),
    }


def process_one(v: dict) -> dict:
    """End-to-end: extract frames → insert into note."""
    vid = v["id"]
    try:
        if not Path(v["video"]).exists():
            return {"id": vid, "status": "error", "error": "video not found"}
        if not Path(v["note"]).exists():
            return {"id": vid, "status": "error", "error": "note not found"}

        # Skip if note already has frame embeds
        existing = Path(v["note"]).read_text(encoding="utf-8")
        if "![frame_" in existing or "![视频截图" in existing or "![Braintrust" in existing:
            return {"id": vid, "status": "skipped", "reason": "already has frames"}

        # Phase 1: Extract frames (sequential due to ffmpeg)
        note_stem = Path(v["note"]).stem
        week_dir = Path(v["note"]).parent
        assets_dir = week_dir / f"{note_stem}-assets"
        assets_dir.mkdir(parents=True, exist_ok=True)

        work_dir = ROOT / "_tmp_watch" / vid
        frame_info, wd = run_watch_extract(Path(v["video"]), work_dir, max_frames=25)

        if not frame_info:
            shutil.rmtree(work_dir, ignore_errors=True)
            return {"id": vid, "status": "error", "error": "no frames extracted"}

        # Copy frames to permanent assets dir
        frames_src = wd / "frames"
        for fi in frame_info:
            src = frames_src / fi["file"]
            if src.exists():
                shutil.copy2(src, assets_dir / fi["file"])
        shutil.rmtree(work_dir, ignore_errors=True)

        print(f"  [{vid}] extracted {len(frame_info)} frames")

        # Phase 2: Insert into note via DeepSeek
        r = insert_frames_into_note(Path(v["note"]), frame_info, assets_dir)
        r["id"] = vid
        r["frames_extracted"] = len(frame_info)
        return r
    except Exception as e:
        return {"id": vid, "status": "error", "error": str(e)[:200]}


def main():
    print(f"=== Extracting frames + inserting into {len(VIDEOS)} notes ===\n")
    print("Phase 1+2 per video (sequential, ffmpeg-bound):\n")

    t0 = time.time()
    results = []

    # Sequential processing per video (ffmpeg IO-bound on Y: drive)
    # but DeepSeek call can overlap with next video's frame extraction
    # Simple sequential for now
    for v in VIDEOS:
        r = process_one(v)
        results.append(r)
        if r["status"] == "ok":
            print(f"  ✅ {r['id']}: {r.get('frames_inserted',0)} frames inserted "
                  f"({r.get('new_chars',0)} chars)")
        elif r["status"] == "skipped":
            print(f"  ⏭️ {r['id']}: {r.get('reason')}")
        else:
            print(f"  ❌ {r['id']}: {r.get('error','')[:80]}")

    elapsed = time.time() - t0
    ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    err = sum(1 for r in results if r["status"] == "error")
    print(f"\n=== Done in {round(elapsed/60,1)} min ===")
    print(f"  ✅ {ok} processed  ⏭️ {skipped} skipped  ❌ {err} failed")

    total_frames = sum(r.get("frames_inserted", 0) for r in results if r["status"] == "ok")
    print(f"  Total frames inserted: {total_frames}")

    report = ROOT / "_frames-report.json"
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
