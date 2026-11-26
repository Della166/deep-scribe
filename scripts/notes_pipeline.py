#!/usr/bin/env python3
"""
notes_pipeline.py — 并发版 SRT→笔记 常驻监控（auto_pipeline.py 的并发升级版）。

轮询视频目录，凡是有 SRT 但还没笔记的视频就提交给线程池跑 video_notes.py，
直到目录内所有视频都有笔记后自动退出（无需外部超时兜底）。

auto_pipeline.py 是串行的（一轮一个视频），适合转写慢、笔记本就快的场景；
本脚本面向 GPU 转写（~16x 实时）已经喂不及笔记消费的场景，把笔记并发到 N 路。

用法:
    python notes_pipeline.py --video-dir "Y:/course" --output "E:/vault/Course" \
        [--workers 2] [--interval 60] [--skip-frames]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".ts"}
# 混合课（视频+纯音频子目录）按文件后缀逐条跳帧：
# 音频无帧可抽，视频照常截图。--audio 的全局强制 skip_frames 只留给纯音频课。
AUDIO_SUFFIXES = {".mp3", ".m4a", ".wav", ".aac", ".flac"}
# yt-dlp 未合并纯流残留（.f398 纯视频/.f251 纯音频，yt-dlp 下载
# 持续产生）——按模式跳过（与 transcribe 侧 find_videos/pending_videos 同款）
YTDL_STREAM_JUNK = re.compile(
    r'\.f\d{1,4}\.(?:mp4|webm|mkv|mov|avi|ts|m4a|mp3|wav|aac|flac)$', re.I)

SCRIPT = Path(__file__).parent.parent / "video_notes.py"
sys.path.insert(0, str(SCRIPT.parent))
from video_notes import lesson_outputs, local_sidecar, safe_note_stem


def scan_videos(video_dir: Path, exclude: set[str] | None = None) -> list[Path]:
    # 单遍 os.walk + 排除目录剪枝（2026-10-13）：与 transcribe 侧
    # find_videos / 队列 pending_videos 同款 —— per-ext rglob 无法剪枝，
    # 网盘病态深树（代码备份目录上千文件）会挂死整个 pipeline；
    # 排除条目命中目录名即整棵不下降，文件条目照旧按路径过滤
    excl = exclude or set()
    videos = []
    # 2026-11-19 扫描心跳：网盘慢 walk（活着的慢）与真挂死的唯一可观测
    # 区别是「有没有新文件枚举出来」。限速心跳——距上次 ≥30s 且本循环
    # 确实枚举出新文件才打一行：慢而活的任意规模扫描持续出声（队列侧
    # 20min 杀手不误杀），真卡死（readdir 阻塞、生成器不 yield）必然
    # 静默 20min 被正确击杀。（大目录批量任务多次全灭的诱因之一）
    _hb_last = 0.0
    for dirpath, dirnames, filenames in os.walk(video_dir):
        dirnames[:] = [
            d for d in dirnames
            if os.path.normcase(os.path.normpath(
                os.path.join(dirpath, d))) not in excl
        ]
        for fn in filenames:
            # yt-dlp 未合并纯流残留（.f398/.f251），与 find_videos 同款
            if YTDL_STREAM_JUNK.search(fn):
                continue
            if os.path.splitext(fn)[1].lower() not in VIDEO_EXTS:
                continue
            p = Path(dirpath) / fn
            if os.path.normcase(os.path.normpath(str(p))) in excl:
                continue
            videos.append(p)
            now = time.time()
            if now - _hb_last >= 30:
                print(f"🫀 scan: {len(videos)} videos @ "
                      f"{os.path.basename(dirpath) or video_dir.name}",
                      flush=True)
                _hb_last = now
    return sorted(v for v in videos
                  if "$RECYCLE" not in str(v) and "_tmp" not in str(v))


def note_path_for(video: Path, output_dir: Path) -> Path:
    return output_dir / f"{safe_note_stem(video)}.md"


def note_done(video: Path, output_dir: Path) -> bool:
    return note_path_for(video, output_dir).is_file()


def gen_note(video: Path, output_dir: Path, skip_frames: bool) -> tuple[str, int, str]:
    cmd = [sys.executable, str(SCRIPT), str(video),
           "--output", str(output_dir)]
    if skip_frames or video.suffix.lower() in AUDIO_SUFFIXES:
        cmd.append("--skip-frames")
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=3600, encoding="utf-8",
            cwd=str(SCRIPT.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ,
                 # 全部为国内直连可达端点（2026-09-06 curl 探测 <1.2s），
                 # 覆盖 generate_note.py 三个 provider，切换无需改这里
                 "NO_PROXY": (os.environ.get("NO_PROXY", "")
                              + ",api.deepseek.com,.deepseek.com"
                              + ",api.kimi.com,.kimi.com"
                              + ",api.moonshot.cn"
                              + ",api.minimaxi.com,.minimaxi.com"),
                 "no_proxy": (os.environ.get("no_proxy", "")
                              + ",api.deepseek.com,.deepseek.com"
                              + ",api.kimi.com,.kimi.com"
                              + ",api.moonshot.cn"
                              + ",api.minimaxi.com,.minimaxi.com")},
        )
        tail = (r.stdout or "")[-200:]
        return (str(video), r.returncode, tail)
    except subprocess.TimeoutExpired:
        return (str(video), -1, "TIMEOUT(60min)")
    except Exception as e:
        return (str(video), -1, str(e)[:200])


def main() -> int:
    ap = argparse.ArgumentParser(description="🔄 并发 SRT→笔记 常驻监控")
    ap.add_argument("--video-dir", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--interval", type=int, default=60,
                    help="扫描间隔秒（默认 60）")
    ap.add_argument("--stable-rounds", type=int, default=3,
                    help="连续 N 轮无新增待办才退出（默认 3）")
    ap.add_argument("--skip-frames", action="store_true")
    ap.add_argument("--audio", action="store_true",
                    help="纯音频课（北电进修班）：扫描含 .mp3/.m4a/.wav，并强制跳帧")
    ap.add_argument("--exclude-file", default=None,
                    help="Text file with one absolute video path per line to skip "
                         "(same semantics as transcribe_cuda_es.py)")
    args = ap.parse_args()

    if args.audio:
        # 音频无帧可抽；顺带让扫描发现音频"视频"以便 SRT↔笔记配对
        VIDEO_EXTS.update({".mp3", ".m4a", ".wav", ".aac", ".flac"})
        args.skip_frames = True

    video_dir = Path(args.video_dir)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    exclude: set[str] = set()
    if args.exclude_file and Path(args.exclude_file).exists():
        exclude = {
            os.path.normcase(os.path.normpath(line.strip()))
            for line in Path(args.exclude_file).read_text(
                encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        print(f"   Exclude:  {len(exclude)} paths")

    print("🔄 Notes Pipeline Monitor (concurrent)")
    print(f"   Video dir: {video_dir}")
    print(f"   Output:    {output_dir}")
    print(f"   Workers:   {args.workers}")
    print(f"   Frames:    {'skip' if args.skip_frames else 'extract'}")
    print("=" * 60, flush=True)

    done: set[str] = set()       # 笔记已生成/已成功
    in_flight: set[str] = set()  # 正在跑，避免重复提交
    submitted_at: dict[str, float] = {}  # 在飞笔记的提交时刻（心跳展示用）
    # 无 SRT 视频的连续等待轮数（2026-10-23 真凶：网盘 stat 抖动让 SRT
    # 时隐时现，「等转录」分支会零输出死循环——banner 后静默 10h+ 的
    # 元凶。等够 NO_SRT_GIVEUP 轮就放弃该视频，日志留痕，管道照常收敛）
    no_srt_rounds: dict[str, int] = {}
    NO_SRT_GIVEUP = 10
    last_beat = time.time()
    lock = threading.Lock()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=args.workers)
    pending_futures: set[concurrent.futures.Future] = set()
    stable = 0

    def harvest():
        nonlocal pending_futures
        finished = {f for f in pending_futures if f.done()}
        for f in finished:
            pending_futures.discard(f)
            name, rc, tail = f.result()
            with lock:
                in_flight.discard(name)
                submitted_at.pop(name, None)
                if rc == 0:
                    done.add(name)
            mark = "✅" if rc == 0 else "❌"
            print(f"{mark} {name} (done={len(done)})", flush=True)
            if rc != 0:
                print(f"   {tail[:150]}", flush=True)

    while True:
        harvest()

        # 心跳：单篇笔记可能 >20min（推理模型 M2.7 + 长视频），子进程输出
        # 是 capture 不外发，submit 后到完成前全程静默会被队列的 20min
        # 无输出击杀误判挂死（2026-09-06 实发 ×10）。每 5min 报一次在飞
        # 状态保活。
        now = time.time()
        if pending_futures and now - last_beat >= 300:
            active = ", ".join(
                f"{n}({(now - submitted_at.get(n, now)) / 60:.0f}min)"
                for n in sorted(in_flight)) or "-"
            print(f"⏳ 心跳 {len(pending_futures)} 篇在飞: {active}", flush=True)
            last_beat = now

        # 扫描超时防护（2026-10-20 实发：os.walk 在网盘上静默挂死 10h）。
        # ⚠️ 不能用 `with ThreadPoolExecutor`：上下文退出会 shutdown(wait=True)，
        # 挂死线程照样把主循环锁死（2026-10-23 实发死锁）。改为裸 executor +
        # 超时后 shutdown(wait=False)，放走挂死线程（仅泄漏一个线程），主循环
        # 继续下一轮。
        scan_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            videos = scan_pool.submit(
                scan_videos, video_dir, exclude).result(timeout=600)
            scan_pool.shutdown(wait=False)
        except concurrent.futures.TimeoutError:
            scan_pool.shutdown(wait=False)
            print("⚠️ 目录扫描 600s 超时（网盘抖动?），本轮跳过下轮重扫",
                  flush=True)
            time.sleep(args.interval)
            continue
        # Include videos still waiting for subtitles when allocating the lesson paths.
        destinations = lesson_outputs(videos, video_dir, output_dir)
        ready = {v for v in videos if local_sidecar(v, ".srt")}
        unfinished = []
        gave_up: set[str] = set()
        for v in videos:
            key = str(v)
            if note_done(v, destinations[v]):
                done.add(key)
                no_srt_rounds.pop(key, None)
                continue
            if v not in ready:
                no_srt_rounds[key] = no_srt_rounds.get(key, 0) + 1
                if no_srt_rounds[key] >= NO_SRT_GIVEUP:
                    gave_up.add(key)
                    print(f"⚠️ 无 SRT 等 {NO_SRT_GIVEUP} 轮，放弃：{key}", flush=True)
                else:
                    unfinished.append(v)
                continue
            no_srt_rounds.pop(key, None)
            unfinished.append(v)
            if key in in_flight:
                continue
            in_flight.add(key)
            submitted_at[key] = time.time()
            fut = pool.submit(gen_note, v, destinations[v], args.skip_frames)
            pending_futures.add(fut)
            print(f"📝 submit: {v.stem[:50]}", flush=True)

        # 收敛判定：目录内所有视频的笔记都已好。没 SRT 的视频先等（转写可能
        # 还没跑完），但连续 NO_SRT_GIVEUP 轮仍无 SRT 视为源缺失/网盘死角，
        # 放弃并留痕——否则网盘 stat 抖动 = 零输出死循环。
        # 2026-11-17：每轮一行心跳——冷扫描/无SRT放弃倒计时/碰撞修复期
        # 都可能长时间无 submit，队列层 20min 无输出击杀会误判挂死
        print(f"🔄 轮询: 扫到 {len(videos)} 待写 {len(unfinished)} "
              f"在飞 {len(pending_futures)} 放弃 {len(gave_up)}", flush=True)
        if not unfinished and not pending_futures:
            stable += 1
            if stable >= args.stable_rounds:
                break
        else:
            stable = 0
        time.sleep(args.interval)

    pool.shutdown(wait=True)
    # 终局盘点：失败了但还想靠"稳定轮次"退出的，最后兜底统计
    videos = scan_videos(video_dir, exclude)
    destinations = lesson_outputs(videos, video_dir, output_dir)
    ready = [v for v in videos if local_sidecar(v, ".srt")]
    total = len(ready)
    good = sum(note_done(v, destinations[v]) for v in ready)
    print("=" * 60)
    print(f"🏁 Notes pipeline finished: {good}/{total} notes ok.")
    return 0 if good == total else 1


if __name__ == "__main__":
    sys.exit(main())
