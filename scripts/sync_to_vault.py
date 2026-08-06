#!/usr/bin/env python3
"""
sync_to_vault.py — 把生成好的笔记同步到 Obsidian vault。

策略：
- 课程源目录：e:/project/生成笔记/AI-Evals-Course/
- Vault 目标：E:/obsidian/dicaijuandacong/AI-Evals-Course/
- 跳过：
  - .raw.md（DeepSeek 原始输出，不需要进 vault）
  - .usage.json（统计文件）
  - .claude-draft.md（早期实验版本）
  - .v4pro-v1.md（迭代版本）
- 保留：
  - 所有最终版 .md
  - assets/ 目录里的截图
  - frame_manifest.json
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

SRC = Path("e:/project/生成笔记/AI-Evals-Course")
DST = Path("E:/obsidian/dicaijuandacong/AI-Evals-Course")

SKIP_SUFFIXES = {".raw.md", ".usage.json"}
SKIP_BASENAME_KEYWORDS = ["claude-draft", "v4pro-v1"]


def should_skip(p: Path) -> bool:
    name = p.name
    for suf in SKIP_SUFFIXES:
        if name.endswith(suf):
            return True
    for kw in SKIP_BASENAME_KEYWORDS:
        if kw in name:
            return True
    return False


def main() -> int:
    if not SRC.exists():
        print(f"ERROR: source not found: {SRC}", file=sys.stderr)
        return 1

    print(f"=== Syncing {SRC} → {DST} ===\n")
    DST.mkdir(parents=True, exist_ok=True)

    stats = {"copied": 0, "skipped": 0, "dirs": 0, "bytes": 0}

    for src_path in SRC.rglob("*"):
        if src_path.is_dir():
            continue

        rel = src_path.relative_to(SRC)
        dst_path = DST / rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)

        if should_skip(src_path):
            stats["skipped"] += 1
            continue

        # Copy if newer or different size
        if dst_path.exists():
            src_mtime = src_path.stat().st_mtime
            dst_mtime = dst_path.stat().st_mtime
            src_size = src_path.stat().st_size
            dst_size = dst_path.stat().st_size
            if src_mtime <= dst_mtime and src_size == dst_size:
                continue  # already up to date

        shutil.copy2(src_path, dst_path)
        stats["copied"] += 1
        stats["bytes"] += src_path.stat().st_size
        print(f"  ✅ {rel}  ({src_path.stat().st_size} bytes)")

    print(f"\n=== Sync complete ===")
    print(f"  Copied: {stats['copied']} files")
    print(f"  Skipped (intermediate versions): {stats['skipped']}")
    print(f"  Total size: {stats['bytes']:,} bytes ({stats['bytes']/1024:.1f} KB)")
    print(f"\n📁 Vault location: {DST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
