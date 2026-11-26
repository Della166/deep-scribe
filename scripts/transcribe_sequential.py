#!/usr/bin/env python3
"""
transcribe_sequential.py — 顺序转写视频为 SRT（单进程，加载一次模型）。

比 transcribe_batch.py 更稳定：不用 ProcessPoolExecutor，
避免 Windows 上多进程 whisper 被杀的问题。

用法:
    python transcribe_sequential.py "Y:/course-dir" [--model small] [--device auto]
"""
from __future__ import annotations

import argparse
import os
import re
import site
import subprocess
import sys
import time
import wave
from pathlib import Path


def _register_nvidia_dll_dirs() -> None:
    """Windows: pip 装的 nvidia-*-cu12 运行库不在 DLL 搜索路径，需显式注册。

    必须在 import faster_whisper 之前调用，否则 cublas64_12.dll 加载失败。
    """
    if os.name != "nt":
        return
    for sp in site.getsitepackages():
        nvidia = Path(sp) / "nvidia"
        if not nvidia.exists():
            continue
        for sub in ["cublas", "cudnn", "cuda_runtime", "cuda_nvrtc"]:
            d = nvidia / sub / "bin"
            if d.exists():
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + ";" + os.environ.get("PATH", "")

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".ts"}


def find_videos(path: Path) -> list[Path]:
    """Find all video files, recursively, that don't have SRT yet."""
    videos = []
    if path.is_file() and path.suffix.lower() in VIDEO_EXTS:
        all_videos = [path]
    else:
        all_videos = []
        for ext in VIDEO_EXTS:
            all_videos.extend(path.glob(f"**/*{ext}"))
        all_videos = [v for v in all_videos
                      if "$RECYCLE" not in str(v) and "_tmp" not in str(v)]
    all_videos.sort()

    # Filter to those without SRT
    pending = []
    skipped = 0
    for v in all_videos:
        if v.with_suffix(".srt").exists():
            skipped += 1
        else:
            pending.append(v)
    return pending, skipped, len(all_videos)


def format_srt_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def read_extracted_pcm(path: Path):
    """Read ffmpeg's mono 16 kHz PCM without a second decode; defer other formats to PyAV."""
    import numpy as np

    try:
        wav = wave.open(str(path), "rb")
    except (wave.Error, EOFError):
        return None
    with wav:
        if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth(), wav.getcomptype()) != (1, 16000, 2, "NONE"):
            return None
        frames = wav.getnframes()
        if not frames:
            return None
        file_bytes = path.stat().st_size
        # Very large WAVs can use RF64 or a placeholder RIFF length; keep PyAV's handling.
        if file_bytes >= 0xFFFFFFFF:
            return None
        if frames * 2 > file_bytes:
            raise ValueError("truncated PCM data")
        audio = np.empty(frames, dtype=np.float32)
        block_frames = 1024 * 1024
        for offset in range(0, frames, block_frames):
            count = min(block_frames, frames - offset)
            block = wav.readframes(count)
            if len(block) != count * 2:
                raise ValueError("truncated PCM data")
            audio[offset:offset + count] = np.frombuffer(block, dtype=np.int16)
    audio *= np.float32(1 / 32768)
    return audio


def transcribe_segments(wav_path: Path, model, language: str | None, *, fast_preprocess: bool):
    options = dict(language=language, beam_size=5)
    if fast_preprocess and language is not None:
        from faster_whisper import __version__

        # This mirrors the normal, non-batched VAD path verified against SDK 1.2.1.
        if __version__ == "1.2.1" and model.feature_extractor.sampling_rate == 16000:
            audio = read_extracted_pcm(wav_path)
            if audio is not None:
                import numpy as np
                from faster_whisper.transcribe import restore_speech_timestamps
                from faster_whisper.vad import VadOptions, get_speech_timestamps

                chunks = get_speech_timestamps(audio, VadOptions())
                # Joining once avoids recopying all previous speech for each new range.
                speech = (np.concatenate([audio[c["start"]:c["end"]] for c in chunks])
                          if chunks else np.empty(0, dtype=np.float32))
                del audio
                segments, _ = model.transcribe(speech, **options, vad_filter=False)
                return restore_speech_timestamps(segments, chunks, 16000) if chunks else segments
    segments, _ = model.transcribe(str(wav_path), **options, vad_filter=True)
    return segments


def transcribe_one(video: Path, model, model_name: str, language: str = "auto", *,
                   fast_preprocess: bool = False) -> dict:
    """Transcribe a single video to SRT using pre-loaded model.

    language: "auto" (Whisper auto-detect) or ISO code like "zh"/"en"/"ja".
    """
    srt_path = video.with_suffix(".srt")
    if srt_path.exists():
        return {"status": "skipped"}

    # Extract audio
    wav_path = video.with_suffix(".whisper_tmp.wav")
    extract_cmd = [
        "ffmpeg", "-y", "-i", str(video),
        "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "pcm_s16le", str(wav_path),
    ]
    r = subprocess.run(extract_cmd, capture_output=True, timeout=600)
    if r.returncode != 0:
        wav_path.unlink(missing_ok=True)
        err = r.stderr.decode("utf-8", errors="replace")[-200:]
        return {"status": "error", "error": f"ffmpeg: {err}"}

    # Get duration
    try:
        dur_r = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, timeout=30,
        )
        duration = float(dur_r.stdout.strip()) if dur_r.stdout.strip() else 0
    except Exception:
        duration = 0

    # Transcribe
    try:
        # "auto" → None (Whisper auto-detect); else pass ISO code
        whisper_lang = None if language == "auto" else language
        segments = transcribe_segments(wav_path, model, whisper_lang, fast_preprocess=fast_preprocess)
        srt_lines = []
        for i, seg in enumerate(segments, 1):
            text = seg.text.strip()
            if text:
                srt_lines.append(
                    f"{i}\n{format_srt_time(seg.start)} --> {format_srt_time(seg.end)}\n{text}\n"
                )
        srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
        return {"status": "ok", "segments": len(srt_lines),
                "duration": duration}
    except Exception as e:
        return {"status": "error", "error": str(e)[:200]}
    finally:
        wav_path.unlink(missing_ok=True)


def main():
    ap = argparse.ArgumentParser(description="🎬 顺序转写视频为 SRT（单进程）")
    ap.add_argument("input", help="视频文件或文件夹")
    ap.add_argument("--model", default="small",
                    help="Whisper 模型 (tiny/base/small/medium)")
    ap.add_argument("--language", default="auto",
                    help="语言代码 (zh/en/ja/...) 或 auto 自检测（默认 auto）")
    ap.add_argument("--device", default="auto",
                    help="auto/cuda/cpu（默认 auto：CUDA 可用则用，失败回退 CPU）")
    ap.add_argument("--fast-preprocess", action="store_true",
                    help="复用抽取的 PCM，一次拼接 VAD 语音段（固定语言，faster-whisper 1.2.1）")
    args = ap.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"❌ Input not found: {input_path}")
        return 1

    pending, skipped, total = find_videos(input_path)

    print(f"🎬 Sequential Transcribe")
    print(f"   Input:  {input_path}")
    print(f"   Model:  {args.model}")
    print(f"   Total:  {total} videos ({skipped} have SRT, {len(pending)} pending)")
    print(f"   Mode:   single process, one at a time")

    if not pending:
        print(f"\n✅ All videos already have SRT. Nothing to do.")
        return 0

    # Load model once —— 注册 nvidia DLL 后再 import faster_whisper（否则 cublas64_12.dll 加载失败）
    print(f"\n⏳ Loading whisper model '{args.model}'...")
    _register_nvidia_dll_dirs()
    from faster_whisper import WhisperModel

    device = args.device
    if device == "auto":
        device = "cuda"  # 先试 CUDA，失败回退 CPU
    try:
        if device == "cuda":
            model = WhisperModel(args.model, device="cuda",
                                 compute_type="float16")
        else:
            model = WhisperModel(args.model, device="cpu",
                                 compute_type="int8", cpu_threads=10)
    except Exception as e:
        if device == "cuda":
            print(f"⚠️  CUDA 加载失败（{e}），回退 CPU")
            model = WhisperModel(args.model, device="cpu",
                                 compute_type="int8", cpu_threads=10)
            device = "cpu"
        else:
            raise
    print(f"✅ Model loaded on {device}.\n")

    t0 = time.time()
    results = []

    for i, video in enumerate(pending, 1):
        name = video.stem[:55]
        print(f"[{i}/{len(pending)}] 🎙️ {name}")
        print(f"        Extracting audio...", end=" ", flush=True)
        vt0 = time.time()
        r = transcribe_one(video, model, args.model, args.language, fast_preprocess=args.fast_preprocess)
        vtime = time.time() - vt0
        if r["status"] == "ok":
            dur_min = r.get("duration", 0) / 60
            print(f"✅ {r['segments']} segments, {dur_min:.0f}min audio → {vtime/60:.1f}min")
            print(f"        SRT: {video.with_suffix('.srt').name}")
        elif r["status"] == "error":
            print(f"❌ {r.get('error', '')[:100]}")
        results.append({"video": str(video), **r})
        sys.stdout.flush()

    elapsed = time.time() - t0
    ok = sum(1 for r in results if r["status"] == "ok")
    err = sum(1 for r in results if r["status"] == "error")

    print(f"\n{'='*60}")
    print(f"✅ Done in {elapsed/60:.1f} min")
    print(f"   {ok} transcribed, {err} failed")
    print(f"{'='*60}")
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
