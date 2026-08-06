#!/usr/bin/env python3
"""
generate_note.py — 用 DeepSeek V4 Pro 把视频课转化为详细中文笔记。

用法:
    python generate_note.py \
        --srt "Y:/.../Lesson 1.srt" \
        --ppt "Y:/.../Lesson 1.pptx" \
        --meta '{"title":"...","course":"...","week":1,"lesson":1}' \
        --output "/path/to/deep-scribe/AI-Evals-Course/Week-01/Lesson-01.md"

依赖:
    pip install python-pptx requests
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
from pptx import Presentation  # type: ignore

CONFIG_PATH = Path.home() / ".config" / "video-notes" / ".env"
PROMPT_PATH = Path(__file__).parent / "prompts" / "course_lesson_system.md"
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
    """Parse SRT into clean timestamped text grouped per minute."""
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


def parse_ppt(pptx_path: Path) -> str:
    """Extract text from PPT, slide by slide."""
    p = Presentation(str(pptx_path))
    out: list[str] = [f"=== PPT: {len(p.slides)} slides ==="]
    for i, slide in enumerate(p.slides, 1):
        texts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    txt = "".join(r.text for r in para.runs).strip()
                    if txt:
                        texts.append(txt)
        if texts:
            out.append(f"\n--- Slide {i} ---")
            out.extend(texts)
    return "\n".join(out)


def build_user_prompt(
    srt_text: str, ppt_text: str | None, meta: dict[str, Any]
) -> str:
    parts: list[str] = []
    parts.append("# 本节课元数据")
    parts.append(json.dumps(meta, ensure_ascii=False, indent=2))
    parts.append("")
    if ppt_text:
        parts.append("# PPT 课件内容（结构）")
        parts.append(ppt_text)
        parts.append("")
    parts.append("# 视频字幕（口播全文，带 [MM:SS] 时间戳）")
    parts.append(srt_text)
    parts.append("")
    parts.append(
        "# 任务\n"
        "基于上面 PPT + 字幕，生成一份超级详细、详略得当的中文学习笔记。\n"
        "严格遵循系统消息里定义的格式和质量要求。\n"
        "所有时间戳保留原 [MM:SS] 形式，方便回看视频。\n"
        "讲师亲历故事（war story）、案例、代码示例、决策清单必须完整保留。\n"
        "不要省略任何技术点。"
    )
    return "\n".join(parts)


def call_deepseek(
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    model: str = MODEL,
    temperature: float = 0.3,
    max_tokens: int = 32000,
) -> tuple[str, dict[str, Any]]:
    """Call DeepSeek with streaming to keep connection alive through proxies."""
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
        if not line:
            continue
        if not line.startswith("data: "):
            continue
        data_str = line[len("data: "):]
        if data_str.strip() == "[DONE]":
            break
        try:
            data = json.loads(data_str)
        except json.JSONDecodeError:
            continue

        chunks_received += 1
        # Print heartbeat every 30s
        now = time.time()
        if now - last_progress > 30:
            elapsed_so_far = round(now - t0, 1)
            print(f"      ... streaming ({chunks_received} chunks, "
                  f"{len(content_parts)} chars, {elapsed_so_far}s)")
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
    ap.add_argument("--srt", required=True, help="Path to English .srt")
    ap.add_argument("--ppt", help="Path to .pptx (optional)")
    ap.add_argument("--meta", required=True, help="JSON string with lesson metadata")
    ap.add_argument("--output", required=True, help="Output .md path")
    ap.add_argument("--model", default=MODEL, help=f"Default: {MODEL}")
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--max-tokens", type=int, default=32000)
    ap.add_argument("--save-raw", action="store_true", help="Save raw DeepSeek output")
    args = ap.parse_args()

    env = load_env()
    api_key = env.get("DEEPSEEK_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        print("ERROR: DEEPSEEK_API_KEY not set in env or ~/.config/video-notes/.env",
              file=sys.stderr)
        return 1

    srt_path = Path(args.srt)
    if not srt_path.exists():
        print(f"ERROR: SRT not found: {srt_path}", file=sys.stderr)
        return 2

    print(f"[1/4] Parsing SRT: {srt_path.name}")
    srt_text = parse_srt(srt_path)
    print(f"      {len(srt_text)} chars, ~{len(srt_text)//4} tokens")

    ppt_text: str | None = None
    if args.ppt:
        ppt_path = Path(args.ppt)
        if ppt_path.exists():
            print(f"[2/4] Parsing PPT: {ppt_path.name}")
            ppt_text = parse_ppt(ppt_path)
            print(f"      {len(ppt_text)} chars")
        else:
            print(f"[!] PPT not found, skipping: {ppt_path}")
    else:
        print("[2/4] No PPT provided")

    meta = json.loads(args.meta)
    system_prompt = PROMPT_PATH.read_text(encoding="utf-8")
    user_prompt = build_user_prompt(srt_text, ppt_text, meta)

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

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    print(f"[4/4] Saved: {output}")

    if args.save_raw:
        raw_path = output.with_suffix(".raw.md")
        raw_path.write_text(content, encoding="utf-8")

    # Save usage stats alongside
    stats_path = output.with_suffix(".usage.json")
    stats_path.write_text(
        json.dumps({**usage, "model": args.model, "output_file": str(output)},
                   indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
