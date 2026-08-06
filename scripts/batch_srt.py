#!/usr/bin/env python3
"""
batch_srt.py — 用 faster-whisper (GPU) 批量生成 .srt 字幕。

用法:
    python batch_srt.py "Y:/课程文件夹/视频"
    python batch_srt.py "D:/video.mp4"
    python batch_srt.py "Y:/课程" --model medium --device cuda

输出:
    在每个视频旁边生成同名 .srt 文件。
    已有 .srt 的视频自动跳过（断点续传）。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from _nvidia_path import setup_nvidia_dlls
setup_nvidia_dlls()

from faster_whisper import WhisperModel


def format_timestamp(seconds: float) -> str:
    """秒 → SRT 时间戳 HH:MM:SS,mmm"""
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds % 1) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def segments_to_srt(segments) -> str:
    """faster-whisper segments → SRT 字符串"""
    lines = []
    for i, seg in enumerate(segments, 1):
        start = format_timestamp(seg.start)
        end = format_timestamp(seg.end)
        text = seg.text.strip()
        if not text:
            continue
        lines.append(f"{i}")
        lines.append(f"{start} --> {end}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def transcribe_one(model, video: Path, language: str = "zh", beam_size: int = 5) -> float:
    """转录单个视频，返回耗时（秒）。"""
    srt_path = video.with_suffix(".srt")
    if srt_path.exists():
        print(f"  [SKIP] 已有字幕: {srt_path.name}")
        return 0.0

    t0 = time.time()
    segments, info = model.transcribe(
        str(video),
        language=language,
        beam_size=beam_size,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
    )
    srt_text = segments_to_srt(segments)
    elapsed = time.time() - t0

    srt_path.write_text(srt_text, encoding="utf-8")
    duration = info.duration if hasattr(info, "duration") else 0
    ratio = elapsed / duration * 100 if duration > 0 else 0
    print(f"  [OK] {srt_path.name}  "
          f"(视频 {duration/60:.1f}min → 转录 {elapsed/60:.1f}min, "
          f"速度 {100/ratio:.1f}x)")
    return elapsed


def main():
    # 行缓冲:确保后台运行时输出实时可见
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

    ap = argparse.ArgumentParser(
        description="🎬 faster-whisper GPU 批量字幕生成",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("input", help="视频文件或文件夹")
    ap.add_argument("--model", default="medium",
                    help="Whisper 模型 (tiny/base/small/medium/large-v3)")
    ap.add_argument("--device", default="cuda", help="cuda / cpu")
    ap.add_argument("--compute-type", default=None,
                    help="float16/int8/int8_float16 (默认: cuda=float16, cpu=int8)")
    ap.add_argument("--language", default="zh", help="语言代码 (默认 zh)")
    ap.add_argument("--beam-size", type=int, default=5, help="Beam search 大小 (默认 5, 提速可用 1)")
    args = ap.parse_args()

    compute_type = args.compute_type
    if compute_type is None:
        compute_type = "float16" if args.device == "cuda" else "int8"

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"❌ 路径不存在: {input_path}")
        sys.exit(1)

    # 收集视频
    if input_path.is_file():
        videos = [input_path]
    else:
        exts = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
        videos = sorted(
            [f for f in input_path.rglob("*") if f.suffix.lower() in exts
             and "$RECYCLE" not in str(f)],
            key=lambda f: f.name,
        )

    if not videos:
        print("❌ 未找到视频文件")
        sys.exit(1)

    total = len(videos)
    done = sum(1 for v in videos if v.with_suffix(".srt").exists())
    todo = total - done
    print(f"📹 共 {total} 个视频，已有字幕 {done}，待处理 {todo}")
    print(f"🤖 模型: {args.model} | 设备: {args.device} | 精度: {compute_type}")
    print(f"🌐 语言: {args.language}")
    print(f"{'='*60}")

    if todo == 0:
        print("✅ 所有视频已有字幕，无需处理")
        return

    # 加载模型
    print(f"⏳ 加载模型 {args.model} ...")
    t_load = time.time()
    model = WhisperModel(args.model, device=args.device, compute_type=compute_type)
    print(f"✅ 模型加载完成 ({time.time() - t_load:.1f}s)")
    print(f"{'='*60}")

    # 逐个处理
    total_elapsed = 0.0
    processed = 0
    for i, video in enumerate(videos, 1):
        srt_exists = video.with_suffix(".srt").exists()
        prefix = f"[{i}/{total}]"
        name = video.stem[:50]
        print(f"{prefix} {name}")

        if srt_exists:
            print(f"  [SKIP] 已有字幕")
            continue

        try:
            elapsed = transcribe_one(model, video, args.language, args.beam_size)
            total_elapsed += elapsed
            processed += 1
        except Exception as e:
            print(f"  [ERROR] {e}")

    print(f"{'='*60}")
    print(f"📊 处理完成: {processed} 个视频, 总耗时 {total_elapsed/60:.1f} 分钟")


if __name__ == "__main__":
    main()
