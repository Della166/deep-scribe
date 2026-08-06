#!/usr/bin/env python3
"""
generate_workshop_note.py — 生成图文版工具实操笔记（嵌截图）。

用法:
    python generate_workshop_note.py \
        --srt "Y:/.../walkthrough.srt" \
        --frames-manifest "path/to/frame_manifest.json" \
        --meta '{"title":"...","presenter":"..."}' \
        --output "out.md"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

CONFIG_PATH = Path.home() / ".config" / "video-notes" / ".env"
PROMPT_PATH = Path(__file__).parent / "prompts" / "workshop_ui_walkthrough_system.md"
MODEL = "deepseek-v4-pro"
API_URL = "https://api.deepseek.com/v1/chat/completions"


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def parse_srt(srt_path: Path) -> str:
    text = srt_path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", text.strip())
    parsed: list[tuple[str, str]] = []
    for b in blocks:
        lines = b.strip().split("\n")
        if len(lines) < 3:
            continue
        m = re.match(
            r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})",
            lines[1],
        )
        if not m:
            continue
        mmss = f"{m.group(1)}:{m.group(2)}"
        content = " ".join(lines[2:]).strip()
        parsed.append((mmss, content))

    out: list[str] = []
    cur_min: str | None = None
    buf: list[str] = []
    for mmss, content in parsed:
        if mmss != cur_min:
            if buf:
                out.append(f"[{cur_min}] " + " ".join(buf))
                buf = []
            cur_min = mmss
        buf.append(content)
    if buf:
        out.append(f"[{cur_min}] " + " ".join(buf))
    return "\n".join(out)


def build_user_prompt(
    srt_text: str,
    frames: list[dict[str, str]],
    meta: dict[str, Any],
) -> str:
    parts: list[str] = []
    parts.append("# 本场 Workshop 元数据")
    parts.append(json.dumps(meta, ensure_ascii=False, indent=2))
    parts.append("")

    parts.append("# 抽取的视频帧清单（按时间排序）")
    parts.append("每张帧带有：文件名、时间戳、相对路径。**你必须在笔记里嵌入这些帧**。")
    parts.append("")
    parts.append("| 文件名 | 时间戳 | 嵌入路径 |")
    parts.append("|--------|--------|---------|")
    for f in frames:
        parts.append(f"| {f['file']} | [{f['timestamp']}] | `{f['path']}` |")
    parts.append("")
    parts.append("**嵌入语法示例**（必须严格遵守）：")
    parts.append("```markdown")
    parts.append(f"![Braintrust UI 界面描述](assets/frame_XXXX.jpg)")
    parts.append("```")
    parts.append("")

    parts.append("# 视频字幕全文（带 [MM:SS] 时间戳）")
    parts.append(srt_text)
    parts.append("")

    parts.append(
        "# 任务\n"
        "基于上面字幕 + 抽取的视频帧，生成一份**图文版**工具实操笔记。\n\n"
        "**强制要求**：\n"
        "1. 必须嵌入**全部** 23 张帧，按时间顺序穿插在合适的位置\n"
        "2. 每张帧配讲解（界面元素 + 操作含义）\n"
        "3. 按视频实际章节组织（开场 → 介绍 → 操作演示 → 收尾）\n"
        "4. 截图嵌入语法严格：`![描述](assets/frame_XXXX.jpg)`\n"
        "5. 末尾附 UI 元素总览表 + 完整操作清单\n"
        "6. 详细！详细！详细！目标 600+ 行"
    )
    return "\n".join(parts)


def call_deepseek(
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    model: str = MODEL,
    temperature: float = 0.4,
    max_tokens: int = 64000,
) -> tuple[str, dict[str, Any]]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    t0 = time.time()
    resp = requests.post(API_URL, headers=headers, json=payload, timeout=900, stream=True)
    resp.raise_for_status()

    content_parts: list[str] = []
    usage: dict[str, Any] = {}
    finish_reason: str | None = None
    chunks_received = 0
    last_progress = time.time()

    for line in resp.iter_lines(decode_unicode=True):
        if not line or not line.startswith("data: "):
            continue
        data_str = line[len("data: "):]
        if data_str.strip() == "[DONE]":
            break
        try:
            data = json.loads(data_str)
        except json.JSONDecodeError:
            continue

        chunks_received += 1
        now = time.time()
        if now - last_progress > 30:
            print(f"      ... streaming ({chunks_received} chunks, "
                  f"{sum(len(p) for p in content_parts)} chars, {round(now-t0,1)}s)")
            last_progress = now

        choices = data.get("choices", [])
        if choices:
            delta = choices[0].get("delta", {})
            if "content" in delta and delta["content"]:
                content_parts.append(delta["content"])
            if choices[0].get("finish_reason"):
                finish_reason = choices[0]["finish_reason"]

        if data.get("usage"):
            usage = data["usage"]

    elapsed = time.time() - t0
    usage["elapsed_seconds"] = round(elapsed, 1)
    usage["finish_reason"] = finish_reason
    usage["chunks_received"] = chunks_received
    return "".join(content_parts), usage


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--srt", required=True)
    ap.add_argument("--frames-manifest", required=True, help="JSON file with frame list")
    ap.add_argument("--meta", required=True, help="JSON metadata")
    ap.add_argument("--output", required=True)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--temperature", type=float, default=0.4)
    ap.add_argument("--max-tokens", type=int, default=64000)
    args = ap.parse_args()

    env = load_env()
    api_key = env.get("DEEPSEEK_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        print("ERROR: DEEPSEEK_API_KEY not set", file=sys.stderr)
        return 1

    srt_path = Path(args.srt)
    print(f"[1/4] Parsing SRT: {srt_path.name}")
    srt_text = parse_srt(srt_path)
    print(f"      {len(srt_text)} chars")

    frames = json.loads(Path(args.frames_manifest).read_text(encoding="utf-8"))
    print(f"[2/4] Loaded {len(frames)} frames")

    meta = json.loads(args.meta)
    system_prompt = PROMPT_PATH.read_text(encoding="utf-8")
    user_prompt = build_user_prompt(srt_text, frames, meta)

    print(f"[3/4] Calling {args.model} ({len(user_prompt)} chars input)...")
    content, usage = call_deepseek(
        api_key=api_key,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=args.model,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
    )
    print(f"      Done in {usage.get('elapsed_seconds')}s")
    print(f"      Tokens: prompt={usage.get('prompt_tokens')} "
          f"completion={usage.get('completion_tokens')} "
          f"reasoning={usage.get('completion_tokens_details', {}).get('reasoning_tokens')}")

    # Strip markdown fence if present
    if content.startswith("```markdown"):
        content = content[len("```markdown"):].lstrip("\n")
    if content.endswith("```"):
        content = content[:-3].rstrip("\n")

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    print(f"[4/4] Saved: {output}")

    stats = {**usage, "model": args.model, "output": str(output)}
    output.with_suffix(".usage.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
