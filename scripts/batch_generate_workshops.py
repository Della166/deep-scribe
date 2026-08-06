#!/usr/bin/env python3
"""
batch_generate_workshops.py — 批量生成 workshop 图文笔记。

对每个 workshop 视频：
1. 调 /watch 抽帧（balanced, max-frames=30）
2. 把帧复制到 vault 的 assets 目录
3. 生成 frame manifest
4. 调 DeepSeek V4 Pro 生成图文 markdown
5. 保存到 vault

为了不让 ffmpeg 占满 CPU，frame 抽取走单线程串行；
DeepSeek 调用用 ThreadPoolExecutor 并行（4 路）。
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
from generate_note import load_env  # type: ignore
from generate_workshop_note import (  # type: ignore
    parse_srt, call_deepseek, build_user_prompt,
)

ROOT = Path("/path/to/deep-scribe/AI-Evals-Course/Workshops")
SRC = Path("Y:/your-course-folder/AI Evals For Engineers & PMs - No.1 Course at Maven")
SKILL_DIR = "C:/Users/YOUR_USERNAME/.claude/plugins/cache/claude-video/watch/0.2.0/skills/watch"

# 9 remaining workshops (HW1&2 Braintrust Part 1 already done)
WORKSHOPS = [
    {
        "id": "HW12-Braintrust-P2",
        "video": SRC / "Tools Workshops HW 1 & 2/1. HW 1&2 walkthrough with Braintrust (pre-recorded) 2.mp4",
        "srt": SRC / "Tools Workshops HW 1 & 2/英文字幕/1. HW 1&2 walkthrough with Braintrust (pre-recorded) 2.srt",
        "title": "HW 1&2 Walkthrough with Braintrust (Part 2)",
        "duration": "short",
    },
    {
        "id": "HW12-Phoenix",
        "video": SRC / "Tools Workshops HW 1 & 2/2. HW 1&2 walkthrough with Phoenix (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 1 & 2/英文字幕/2. HW 1&2 walkthrough with Phoenix (pre-recorded).srt",
        "title": "HW 1&2 Walkthrough with Phoenix",
        "duration": "medium",
    },
    {
        "id": "HW12-LangSmith",
        "video": SRC / "Tools Workshops HW 1 & 2/3. HW 1&2 walkthrough with LangSmith (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 1 & 2/英文字幕/3. HW 1&2 walkthrough with LangSmith (pre-recorded).srt",
        "title": "HW 1&2 Walkthrough with LangSmith",
        "duration": "long",
    },
    {
        "id": "HW3-Braintrust",
        "video": SRC / "Tools Workshops HW 3/1. HW 3 walkthrough with Braintrust (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 3/英文字幕/1. HW 3 walkthrough with Braintrust (pre-recorded).srt",
        "title": "HW 3 Walkthrough with Braintrust",
        "duration": "medium",
    },
    {
        "id": "HW3-Phoenix",
        "video": SRC / "Tools Workshops HW 3/2. HW 3 walkthrough with Phoenix (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 3/英文字幕/2. HW 3 walkthrough with Phoenix (pre-recorded).srt",
        "title": "HW 3 Walkthrough with Phoenix",
        "duration": "medium",
    },
    {
        "id": "HW4-Braintrust",
        "video": SRC / "Tools Workshops HW 4/1. HW 4 walkthrough with Braintrust (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 4/英文字幕/1. HW 4 walkthrough with Braintrust (pre-recorded).srt",
        "title": "HW 4 Walkthrough with Braintrust",
        "duration": "medium",
    },
    {
        "id": "HW4-Phoenix",
        "video": SRC / "Tools Workshops HW 4/2. HW 4 walkthrough with Phoenix (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 4/英文字幕/2. HW 4 walkthrough with Phoenix (pre-recorded).srt",
        "title": "HW 4 Walkthrough with Phoenix",
        "duration": "medium",
    },
    {
        "id": "HW5-Braintrust",
        "video": SRC / "Tools Workshops HW 5/1. HW 5 walkthrough with Braintrust (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 5/英文字幕/1. HW 5 walkthrough with Braintrust (pre-recorded).srt",
        "title": "HW 5 Walkthrough with Braintrust",
        "duration": "medium",
    },
    {
        "id": "HW5-Phoenix",
        "video": SRC / "Tools Workshops HW 5/2. HW 5 walkthrough with Phoenix (pre-recorded).mp4",
        "srt": SRC / "Tools Workshops HW 5/英文字幕/2. HW 5 walkthrough with Phoenix (pre-recorded).srt",
        "title": "HW 5 Walkthrough with Phoenix",
        "duration": "medium",
    },
]


def run_watch_extract(video_path: Path, out_dir: Path) -> tuple[list[dict], Path]:
    """Run watch.py on a video and return (frame_manifest, work_dir)."""
    work_dir = out_dir / "_tmp_watch"
    work_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "python",
        f"{SKILL_DIR}/scripts/watch.py",
        str(video_path),
        "--detail", "balanced",
        "--max-frames", "30",
        "--no-whisper",
        "--out-dir", str(work_dir),
    ]
    print(f"    [watch] extracting frames from {video_path.name}...")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=900, encoding="utf-8")
    if result.returncode != 0:
        print(f"    [watch] FAILED: {result.stderr[:300]}")
        return [], work_dir

    # Find the frames directory inside work_dir
    frames_dir = work_dir / "frames"
    if not frames_dir.exists():
        return [], work_dir

    # Parse watch output to get timestamps
    output = result.stdout
    frame_info = []
    for line in output.split("\n"):
        m = re.match(r".*frames[/\\](frame_\d+\.jpg).*\(t=(\d+:\d+)", line)
        if m:
            frame_info.append({"file": m.group(1), "timestamp": m.group(2)})

    return frame_info, work_dir


def process_one_workshop(ws: dict) -> dict:
    """Process one workshop end-to-end."""
    wid = ws["id"]
    try:
        ws_dir = ROOT / f"HW-{wid.replace('-', '-')}"
        ws_dir.mkdir(parents=True, exist_ok=True)
        assets_dir = ws_dir / "assets"
        assets_dir.mkdir(exist_ok=True)

        # Step 1: extract frames
        frame_info, work_dir = run_watch_extract(Path(ws["video"]), ws_dir)
        if not frame_info:
            return {"id": wid, "status": "error", "error": "no frames extracted"}
        # Copy frames to assets
        src_frames = work_dir / "frames"
        for fi in frame_info:
            src = src_frames / fi["file"]
            if src.exists():
                shutil.copy2(src, assets_dir / fi["file"])
            fi["path"] = f"assets/{fi['file']}"
        # Clean tmp
        shutil.rmtree(work_dir, ignore_errors=True)

        # Save manifest
        manifest_path = ws_dir / "frame_manifest.json"
        manifest_path.write_text(
            json.dumps(frame_info, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(f"  ✅ {wid}: {len(frame_info)} frames extracted")

        # Step 2: generate note via DeepSeek
        env = load_env()
        api_key = env["DEEPSEEK_API_KEY"]
        srt_text = parse_srt(Path(ws["srt"]))

        system_prompt = (Path(__file__).parent / "prompts" / "workshop_ui_walkthrough_system.md").read_text(encoding="utf-8")
        meta = {
            "title": ws["title"],
            "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
            "presenter": "Braintrust/Phoenix/LangSmith Team",
            "workshop": wid,
            "video": str(ws["video"]),
        }
        user_prompt = build_user_prompt(srt_text, frame_info, meta)

        t0 = time.time()
        content, usage = call_deepseek(
            api_key=api_key,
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

        note_path = ws_dir / f"{wid}.md"
        note_path.write_text(content, encoding="utf-8")

        return {
            "id": wid, "status": "ok",
            "frames": len(frame_info),
            "lines": content.count("\n") + 1,
            "chars": len(content),
            "elapsed": round(elapsed, 1),
            "note": str(note_path),
            "tokens_completion": usage.get("completion_tokens"),
        }
    except Exception as e:
        import traceback
        return {"id": wid, "status": "error", "error": str(e),
                "trace": traceback.format_exc()[:500]}


def main():
    print(f"=== Batch generating {len(WORKSHOPS)} workshops ===\n")
    print("Phase 1: Frame extraction (sequential, ffmpeg-bound)")
    print("Phase 2: DeepSeek generation (4-way parallel)\n")

    # Phase 1: extract frames for ALL workshops first (sequential — ffmpeg CPU bound)
    prepared = []
    for ws in WORKSHOPS:
        print(f"\n[{ws['id']}] frame extraction...")
        result = run_watch_extract(Path(ws["video"]), ROOT / f"HW-{ws['id']}")
        frame_info, work_dir = result

        if not frame_info:
            print(f"  ❌ {ws['id']}: no frames")
            continue

        # Copy frames to permanent assets dir
        ws_dir = ROOT / f"HW-{ws['id']}"
        ws_dir.mkdir(parents=True, exist_ok=True)
        assets_dir = ws_dir / "assets"
        assets_dir.mkdir(exist_ok=True)
        for fi in frame_info:
            src = work_dir / "frames" / fi["file"]
            if src.exists():
                shutil.copy2(src, assets_dir / fi["file"])
            fi["path"] = f"assets/{fi['file']}"
        shutil.rmtree(work_dir, ignore_errors=True)

        # Save manifest
        (ws_dir / "frame_manifest.json").write_text(
            json.dumps(frame_info, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        prepared.append((ws, frame_info, ws_dir))
        print(f"  ✅ {ws['id']}: {len(frame_info)} frames saved")

    print(f"\n=== Phase 1 done: {len(prepared)} workshops prepared ===\n")
    print("Phase 2: DeepSeek generation (4-way parallel)...")

    def gen_one(item):
        ws, frame_info, ws_dir = item
        try:
            env = load_env()
            api_key = env["DEEPSEEK_API_KEY"]
            srt_text = parse_srt(Path(ws["srt"]))
            system_prompt = (Path(__file__).parent / "prompts" / "workshop_ui_walkthrough_system.md").read_text(encoding="utf-8")
            meta = {
                "title": ws["title"],
                "course": "AI Evals For Engineers & PMs (Maven, Cohort 2)",
                "workshop": ws["id"],
                "video": str(ws["video"]),
            }
            user_prompt = build_user_prompt(srt_text, frame_info, meta)

            t0 = time.time()
            content, usage = call_deepseek(
                api_key=api_key,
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

            note_path = ws_dir / f"{ws['id']}.md"
            note_path.write_text(content, encoding="utf-8")
            return {
                "id": ws["id"], "status": "ok",
                "frames": len(frame_info),
                "lines": content.count("\n") + 1,
                "chars": len(content),
                "elapsed": round(elapsed, 1),
                "note": str(note_path),
            }
        except Exception as e:
            return {"id": ws["id"], "status": "error", "error": str(e)}

    results = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {ex.submit(gen_one, item): item[0]["id"] for item in prepared}
        for fut in as_completed(futures):
            r = fut.result()
            results.append(r)
            if r["status"] == "ok":
                print(f"  ✅ {r['id']}: {r['lines']} lines, {r['chars']} chars, {r['elapsed']}s")
            else:
                print(f"  ❌ {r['id']}: {r['error']}")

    ok = sum(1 for r in results if r["status"] == "ok")
    err = sum(1 for r in results if r["status"] == "error")
    print(f"\n=== Done: {ok} ok, {err} failed ===")

    report = ROOT / "_batch-report-workshops.json"
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Report: {report}")
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
