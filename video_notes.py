#!/usr/bin/env python3
"""
video_notes.py — 统一的视频笔记生成工具。

用法:
    # 处理整个文件夹
    python video_notes.py "Y:/courses/your-course"

    # 处理单个视频
    python video_notes.py "D:/video.mp4"

    # 处理网络视频（YouTube/抖音/B站等）
    python video_notes.py "https://youtu.be/xxx"

    # 指定输出到 Obsidian vault
    python video_notes.py "Y:/课程" --output "E:/obsidian/your-vault/Course-Notes"

    # 跳过某些步骤
    python video_notes.py "D:/video.mp4" --skip-frames --skip-enhance

功能（全自动流水线）:
    1. 解析输入（文件夹 / 文件 / URL）
    2. 提取字幕（yt-dlp 拉取 / Whisper 兜底）+ PPT（如有）
    3. 抽取视频关键帧（claude-video /watch）
    4. 调 DeepSeek V4 Pro 生成百度风格图文笔记
    5. 追加 📊 知识小结表
    6. 增强 ==高亮== + Obsidian Callout
    7. 输出到指定目录（默认 vault）

依赖:
    - DeepSeek API key (~/.config/video-notes/.env)
    - claude-video 插件 (~/​.claude/plugins/cache/claude-video/)
    - ffmpeg + yt-dlp + python-pptx

环境:
    Python 3.10+, Windows/macOS/Linux
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

# Add scripts dir to path
PROJECT_DIR = Path(__file__).parent
SCRIPTS_DIR = PROJECT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from generate_note import load_env, call_deepseek, parse_srt  # type: ignore

# Constants
# Auto-detect claude-video skill dir (portable)
def _find_skill_dir() -> str:
    # 1. Env var override
    env = os.environ.get("CLAUDE_VIDEO_SKILL_DIR")
    if env and Path(env).exists():
        return env
    # 2. Default Claude Code location (Windows)
    home = Path.home()
    candidates = list((home / ".claude/plugins/cache/claude-video").glob("watch/*/skills/watch"))
    if candidates:
        return str(candidates[-1])  # latest version
    # 3. Mac/Linux defaults
    for p in [
        home / ".claude/plugins/cache/claude-video",
        home / ".config/claude-video",
    ]:
        if p.exists():
            candidates = list(p.glob("watch/*/skills/watch"))
            if candidates:
                return str(candidates[-1])
    # 4. Fallback (original)
    return "C:/Users/YOUR_USERNAME/.claude/plugins/cache/claude-video/watch/0.2.0/skills/watch"

def _find_default_vault() -> Path:
    env = os.environ.get("OBSIDIAN_VAULT")
    if env:
        return Path(env)
    home = Path.home()
    # Common vault locations
    for candidate in [
        home / "Documents" / "Obsidian" / "your-vault",
        Path("E:/obsidian/your-vault"),
        Path("/Users/your-username/obsidian/your-vault"),
    ]:
        if candidate.exists():
            return candidate
    return Path("E:/obsidian/your-vault")  # fallback

SKILL_DIR = _find_skill_dir()
DEFAULT_VAULT = _find_default_vault()
PROMPT_LESSON = SCRIPTS_DIR / "prompts" / "course_lesson_system.md"
PROMPT_WORKSHOP = SCRIPTS_DIR / "prompts" / "workshop_ui_walkthrough_system.md"


# ============================================================
# STEP 1: Input detection
# ============================================================

def detect_input_type(input_str: str) -> dict:
    """Auto-detect input type and return metadata."""
    # URL?
    if input_str.startswith(("http://", "https://")):
        return {"kind": "url", "url": input_str}

    p = Path(input_str)
    if not p.exists():
        raise FileNotFoundError(f"Input not found: {input_str}")

    if p.is_dir():
        return {"kind": "folder", "path": p}
    elif p.suffix.lower() in [".mp4", ".mov", ".mkv", ".webm", ".avi"]:
        return {"kind": "video", "path": p}
    elif p.suffix.lower() == ".srt":
        return {"kind": "srt", "path": p}
    else:
        raise ValueError(f"Unsupported input: {input_str}")


def scan_folder(folder: Path) -> list[dict]:
    """Scan a folder for videos + matching SRT/PPT."""
    videos = []
    for ext in ["*.mp4", "*.mov", "*.mkv", "*.webm"]:
        for v in folder.glob(f"**/{ext}"):
            if "$RECYCLE" in str(v) or "_tmp" in str(v):
                continue
            stem = v.stem
            # Look for SRT
            srt = None
            for srt_glob in [f"{stem}.srt", f"{stem.replace('%3a', ':')}.srt"]:
                matches = list(folder.glob(f"**/{srt_glob}"))
                if matches:
                    srt = matches[0]
                    break
            # Look for PPT
            ppt = None
            for ppt_glob in [f"{stem}.pptx", f"Lesson*.pptx"]:
                matches = list(folder.glob(f"**/{ppt_glob}"))
                if matches:
                    ppt = matches[0]
                    break

            # Determine type
            vname = v.name.lower()
            if any(k in vname for k in ["workshop", "walkthrough", "tutorial"]):
                vtype = "workshop"
            elif "office" in vname or "optional" in vname:
                vtype = "office-hours"
            else:
                vtype = "lesson"

            videos.append({
                "video": v, "srt": srt, "ppt": ppt, "type": vtype,
                "name": v.stem,
            })
    return videos


# ============================================================
# STEP 2: Frame extraction (claude-video /watch)
# ============================================================

def extract_frames(video: Path, work_dir: Path, max_frames: int = 25) -> list[dict]:
    """Run /watch to extract frames. Returns list of {file, timestamp}."""
    work_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "python", f"{SKILL_DIR}/scripts/watch.py", str(video),
        "--detail", "balanced",
        "--max-frames", str(max_frames),
        "--no-whisper",
        "--out-dir", str(work_dir),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=900, encoding="utf-8")
    except subprocess.TimeoutExpired:
        return []

    if result.returncode != 0:
        return []

    frames_dir = work_dir / "frames"
    if not frames_dir.exists():
        return []

    frame_info = []
    for line in result.stdout.split("\n"):
        m = re.search(r"frames[/\\](frame_\d+\.jpg).*\(t=(\d+:\d+)", line)
        if m:
            frame_info.append({"file": m.group(1), "timestamp": m.group(2)})
    return frame_info


# ============================================================
# STEP 3: Note generation (DeepSeek V4 Pro)
# ============================================================

def build_user_prompt(srt_text: str, ppt_text: Optional[str], meta: dict,
                      frames: Optional[list[dict]] = None) -> str:
    """Build the user prompt for DeepSeek."""
    parts = ["# 本节课元数据", json.dumps(meta, ensure_ascii=False, indent=2), ""]

    if ppt_text:
        parts += ["# PPT 课件内容（结构）", ppt_text, ""]

    if frames:
        parts += [
            "# 抽取的视频帧清单（按时间排序，必须嵌入）",
            "| 文件名 | 时间戳 | 嵌入路径 |",
            "|--------|--------|---------|",
        ]
        for f in frames:
            parts.append(f"| {f['file']} | [{f['timestamp']}] | `assets/{f['file']}` |")
        parts.append("")

    parts += [
        "# 视频字幕（口播全文，带 [MM:SS] 时间戳）",
        srt_text, "",
        "# 任务",
        "基于上面素材，生成一份**超级详细 + 详略得当**的中文学习笔记。",
        "严格遵循系统消息里定义的百度网盘图文笔记风格。",
        "英文术语保留原文（LLM Judge / RAG / Few-shot 等）。",
        "⚠️ 隐私保护：所有真实姓名（讲师、学员、投稿人等）一律用化名（如'讲师'、'某同学A'、'某同学B'）替代，绝不出现任何真实姓名。",
        "末尾必须有：📊 知识小结表 + 💬 关键金句 + 📚 关键术语对照。",
        ("必须嵌入所有视频帧。" if frames else "没有视频帧，跳过截图嵌入。"),
    ]
    return "\n".join(parts)


def parse_ppt(ppt_path: Path) -> str:
    """Extract text from PPT."""
    from pptx import Presentation
    # Use file handle for Chinese path compatibility
    with open(ppt_path, "rb") as f:
        p = Presentation(f)
    parts = [f"=== PPT: {len(p.slides)} slides ==="]
    for i, slide in enumerate(p.slides, 1):
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    txt = "".join(r.text for r in para.runs).strip()
                    if txt:
                        texts.append(txt)
        if texts:
            parts.append(f"\n--- Slide {i} ---")
            parts.extend(texts)
    return "\n".join(parts)


def generate_note(srt_path: Path, ppt_path: Optional[Path],
                  frames: list[dict], meta: dict,
                  output: Path, prompt_path: Path = PROMPT_LESSON) -> dict:
    """Generate a complete note via DeepSeek."""
    srt_text = parse_srt(srt_path)
    ppt_text = parse_ppt(ppt_path) if ppt_path and ppt_path.exists() else None

    system_prompt = prompt_path.read_text(encoding="utf-8")
    user_prompt = build_user_prompt(srt_text, ppt_text, meta, frames)

    env = load_env()
    t0 = time.time()
    content, usage = call_deepseek(
        api_key=env["DEEPSEEK_API_KEY"],
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=0.5,
        max_tokens=64000,
    )
    elapsed = time.time() - t0

    # Strip fence
    if content.startswith("```markdown"):
        content = content[len("```markdown"):].lstrip("\n")
    if content.endswith("```"):
        content = content[:-3].rstrip("\n")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")

    return {
        "output": str(output),
        "lines": content.count("\n") + 1,
        "chars": len(content),
        "elapsed": round(elapsed, 1),
        "frames": len(frames),
    }


# ============================================================
# STEP 4: Enhancement (highlights + callouts)
# ============================================================

ENHANCE_SYSTEM_PROMPT = """你是 Obsidian 笔记美化专家。给已有中文技术笔记精准追加视觉元素。

## 工具

### `==高亮==`（Obsidian 黄色高亮）
- 每份笔记最多 8 处
- 只标记：核心定义 / 关键数字 / 反直觉洞察 / 关键判断
- 不要标记整段，只包关键短语

### Obsidian Callout 块
- 每份最多 4 个
- 类型：`> [!tip] 关键洞察` / `> [!warning] 常见陷阱` / `> [!note] 补充说明` / `> [!quote] 讲师原话`
- 内容简洁（2-4 行）

## 约束
- 不改原意，不删内容
- 保留所有 frontmatter / 时间戳 / 表格 / 图片
- 不在表格单元格或代码块内用高亮
- 完整输出整篇笔记，不要前后缀解释
"""


def enhance_note(note_path: Path) -> dict:
    """Add highlights + callouts to a note."""
    content = note_path.read_text(encoding="utf-8")
    if content.count("==") >= 10:
        return {"status": "skipped", "reason": "already enhanced"}

    env = load_env()
    user_prompt = f"""# 任务
对下面笔记做精准增强：
1. 找 5-8 个关键句，用 `==xxx==` 标记核心短语
2. 找 2-4 处洞察，转成 Obsidian Callout 块
3. 保留所有原内容、结构、时间戳、frontmatter

# 原笔记
{content}

# 输出
直接输出完整修改后的笔记 markdown。"""

    new_content, usage = call_deepseek(
        api_key=env["DEEPSEEK_API_KEY"],
        system_prompt=ENHANCE_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        temperature=0.2,
        max_tokens=32000,
    )

    if new_content.startswith("```markdown"):
        new_content = new_content[len("```markdown"):].lstrip("\n")
    if new_content.endswith("```"):
        new_content = new_content[:-3].rstrip("\n")

    if len(new_content) < len(content) * 0.7:
        return {"status": "error", "error": "content shrunk too much"}

    note_path.write_text(new_content, encoding="utf-8")
    highlights = new_content.count("==") // 2
    callouts = sum(new_content.count(f"[!{t}]") for t in ["tip", "warning", "note", "quote"])
    return {"status": "ok", "highlights": highlights, "callouts": callouts}


# ============================================================
# STEP 5: Process single video
# ============================================================

def process_video(video: Path, srt: Optional[Path], ppt: Optional[Path],
                  vtype: str, output_dir: Path,
                  skip_frames: bool = False, skip_enhance: bool = False,
                  progress_prefix: str = "") -> dict:
    """Full pipeline for one video."""
    name = video.stem
    print(f"{progress_prefix}[{name[:50]}] type={vtype}")

    # Need SRT — try to find alongside
    if not srt:
        # Look in same dir or 英文字幕/ subfolder
        candidates = [
            video.with_suffix(".srt"),
            video.parent / "英文字幕" / f"{video.stem}.srt",
        ]
        for c in candidates:
            if c.exists():
                srt = c
                break
    if not srt:
        return {"status": "error", "error": "no SRT found"}

    # Output paths
    safe_name = re.sub(r"[^\w\-]+", "_", name)[:80]
    note_path = output_dir / f"{safe_name}.md"
    assets_dir = output_dir / f"{safe_name}-assets"

    # Skip if already done
    if note_path.exists():
        existing = note_path.read_text(encoding="utf-8")
        if "知识小结" in existing and ("==" in existing or skip_enhance):
            return {"status": "skipped", "reason": "already done"}

    # Phase 1: Frame extraction (if workshop/tutorial and not skipped)
    frames = []
    if not skip_frames and vtype in ["workshop", "tutorial", "lesson"]:
        work_dir = output_dir / "_tmp_watch"
        print(f"{progress_prefix}  extracting frames...", end=" ", flush=True)
        frames = extract_frames(video, work_dir, max_frames=25)
        if frames:
            assets_dir.mkdir(parents=True, exist_ok=True)
            frames_src = work_dir / "frames"
            for fi in frames:
                src = frames_src / fi["file"]
                if src.exists():
                    shutil.copy2(src, assets_dir / fi["file"])
            print(f"{len(frames)} frames")
        else:
            print("0 frames (skip)")
        shutil.rmtree(work_dir, ignore_errors=True)

    # Phase 2: Generate note
    meta = {
        "title": name.replace("%3a", ":").replace("_", " "),
        "video": str(video),
        "type": vtype,
        "source": "local",
    }
    prompt_path = PROMPT_WORKSHOP if vtype == "workshop" else PROMPT_LESSON

    print(f"{progress_prefix}  generating note...", end=" ", flush=True)
    try:
        r = generate_note(srt, ppt, frames, meta, note_path, prompt_path)
        print(f"{r['lines']} lines, {r['elapsed']}s")
    except Exception as e:
        print(f"FAILED: {e}")
        return {"status": "error", "error": str(e)[:200]}

    # Phase 3: Enhance (highlights + callouts)
    if not skip_enhance:
        print(f"{progress_prefix}  enhancing (highlights + callouts)...", end=" ", flush=True)
        try:
            er = enhance_note(note_path)
            if er["status"] == "ok":
                print(f"{er['highlights']} highlights + {er['callouts']} callouts")
            else:
                print(f"{er.get('status')}: {er.get('reason', er.get('error', ''))[:50]}")
        except Exception as e:
            print(f"enhance failed: {e}")

    return {"status": "ok", **r}


# ============================================================
# MAIN
# ============================================================

def main():
    ap = argparse.ArgumentParser(
        description="🎬 视频笔记生成工具 — 一键把视频课变成 Obsidian 笔记",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 处理整个文件夹
  python video_notes.py "Y:/courses/your-course"

  # 处理单个视频
  python video_notes.py "D:/lesson.mp4"

  # 指定输出
  python video_notes.py "D:/video.mp4" --output "E:/obsidian/your-vault/My-Course"

  # 只deep-scribe，跳过截图（更快）
  python video_notes.py "D:/folder" --skip-frames

  # 跳过截图和高亮（最快，纯文字版）
  python video_notes.py "D:/folder" --skip-frames --skip-enhance
        """,
    )
    ap.add_argument("input", help="Folder / video file / URL")
    ap.add_argument("--output", default=str(DEFAULT_VAULT / "Video-Notes"),
                    help=f"Output dir (default: {DEFAULT_VAULT}/Video-Notes)")
    ap.add_argument("--skip-frames", action="store_true",
                    help="Skip frame extraction (faster, no screenshots)")
    ap.add_argument("--skip-enhance", action="store_true",
                    help="Skip highlights + callouts")
    ap.add_argument("--skip-summary", action="store_true",
                    help="Skip knowledge summary (auto-included by prompt anyway)")
    args = ap.parse_args()

    print("🎬 Video Notes Pipeline")
    print(f"   Input:   {args.input}")
    print(f"   Output:  {args.output}\n")

    # Detect input
    try:
        info = detect_input_type(args.input)
    except (FileNotFoundError, ValueError) as e:
        print(f"❌ {e}")
        return 1

    output_dir = Path(args.output)

    # Route based on input type
    if info["kind"] == "url":
        print("🌐 URL input detected — needs yt-dlp download first.")
        print("   This is supported via /watch directly. Use:")
        print(f"   /watch {info['url']}")
        return 0

    if info["kind"] in ("video", "srt"):
        # Single file — wrap in list
        v = info["path"]
        videos = [{
            "video": v, "srt": v.with_suffix(".srt"),
            "ppt": None, "type": "lesson", "name": v.stem,
        }]
    elif info["kind"] == "folder":
        print(f"📁 Scanning folder: {info['path']}")
        videos = scan_folder(info["path"])
        print(f"   Found {len(videos)} videos\n")
    else:
        print(f"❌ Unsupported: {info}")
        return 1

    # Process each
    t0 = time.time()
    results = []
    for i, v in enumerate(videos, 1):
        prefix = f"[{i}/{len(videos)}] "
        r = process_video(
            v["video"], v.get("srt"), v.get("ppt"), v["type"],
            output_dir, args.skip_frames, args.skip_enhance, prefix,
        )
        r["name"] = v["name"]
        results.append(r)

    # Summary
    elapsed = time.time() - t0
    ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    err = sum(1 for r in results if r["status"] == "error")

    print(f"\n{'='*60}")
    print(f"✅ Done in {round(elapsed/60,1)} min")
    print(f"   {ok} ok, {skipped} skipped, {err} failed")
    print(f"📁 Output: {output_dir}")
    print(f"{'='*60}")

    # Save report
    report = output_dir / "_video-notes-report.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
