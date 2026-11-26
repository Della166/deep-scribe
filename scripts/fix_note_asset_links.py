#!/usr/bin/env python3
"""fix_note_asset_links.py — 修复笔记内图片 embed 断链。

根因（2026-11-23 实证）：笔记文件名与 assets 目录名用了两套 sanitize 口径——
  笔记名 : "[2.114]--114-B2-ML-Greece_and_Rome-古典文明影响" → ML_Greece（- 转 _）
  目录名 : 同一 stem                                    → ML-Greece（保留 -）
于是笔记正文里的 ![](assets/<笔记名口径>-assets/frame_XXXX.jpg) 指向的目录不存在，
Obsidian 渲染为裂图。修法：按「去掉所有 - 和 _ 后完全相同」匹配实际磁盘目录，
把链接重写到真实路径。

同时报告「真缺」：frame 序号超过该目录实际抽帧数（模型引用了不存在的帧），
这类无法靠改路径修复，交由 --drop-missing 删除坏 embed 行。

用法:
    python scripts/fix_note_asset_links.py --vault "E:/obsidian/your-vault"            # dry-run
    python scripts/fix_note_asset_links.py --vault "E:/obsidian/your-vault" --apply    # 落盘
    python scripts/fix_note_asset_links.py --vault "..." --apply --drop-missing
幂等：修完再跑，0 变更。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

EMBED = re.compile(r"(!\[\[[^\]|]+(?:\|[^\]]*)?\]\]|!\[[^\]]*\]\([^)]+\))")
TARGET = re.compile(r"!\[\[([^\]|]+)(?:\|[^\]]*)?\]\]|!\[[^\]]*\]\(([^)]+)\)")
MD_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def num_of(name: str) -> str:
    """取文件名中的数字串（去掉前导零），用于零填充差异匹配。"""
    m = re.search(r"(\d+)", name)
    return m.group(1).lstrip("0") or "0" if m else ""


def resolve_file(resolved_dir: Path, wanted: str, alt: str) -> str | None:
    """在 resolved_dir 里找 wanted 的正确文件名。
    兜底顺序：① alt 文本名 ② 数字相同（零填充不同）③ 原名。
    返回实际存在的文件名，不存在返回 None。"""
    if (resolved_dir / wanted).exists():
        return wanted
    if alt and "/" not in alt and "\\" not in alt:
        cand = alt.strip()
        if cand.lower().endswith(IMG_EXT) and (resolved_dir / cand).exists():
            return cand
    if wanted.lower().endswith(IMG_EXT):
        wn = num_of(wanted)
        if wn:
            for f in resolved_dir.iterdir():
                if f.is_file() and f.name.lower().endswith(IMG_EXT) \
                        and num_of(f.name) == wn:
                    return f.name
    return None


def norm(s: str) -> str:
    """路径归一化：去掉所有分隔符差异（- _ / \\），用于同名目录匹配。"""
    return re.sub(r"[-_/\\]", "", s)


def fix_vault(vault: Path, apply: bool, drop_missing: bool) -> dict:
    stats = {"notes": 0, "embeds": 0, "ok": 0, "rewritten": 0,
             "missing_frames": 0, "dropped": 0, "dirs": []}
    for md in sorted(vault.rglob("*.md")):
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        stats["notes"] += 1
        assets_dir = md.parent / "assets"
        # 建立 归一化名 -> 实际目录名 的映射（仅本笔记同级的 assets/）
        disk_dirs: dict[str, str] = {}
        if assets_dir.is_dir():
            for d in assets_dir.iterdir():
                if d.is_dir():
                    disk_dirs.setdefault(norm(d.name), d.name)
        new_text = text
        changed = False
        for m in list(EMBED.finditer(text)):
            whole = m.group(1)
            tm = TARGET.search(whole)
            if not tm:
                continue
            tgt = (tm.group(1) or tm.group(2) or "").strip()
            low = tgt.lower().split("?")[0]
            if not low.endswith(IMG_EXT) or low.startswith("http"):
                continue
            stats["embeds"] += 1
            if (md.parent / tgt).exists():
                stats["ok"] += 1
                continue
            tpath = Path(tgt.replace("\\", "/"))
            tdir, tfile = tpath.parent.name, tpath.name
            actual = disk_dirs.get(norm(tdir))
            alt = ""
            mi = MD_IMAGE.search(whole)
            if mi:
                alt = mi.group(1)
            if actual:
                # 目录名口径统一后，再修文件名（零填充 / alt 文本纠正）
                rdir = assets_dir / actual
                real_name = resolve_file(rdir, tfile, alt)
                if real_name:
                    new_tgt = str(tpath.parent.parent / actual / real_name).replace("\\", "/")
                    if new_tgt != tgt:
                        new_text = new_text.replace(whole, whole.replace(tgt, new_tgt))
                        stats["rewritten"] += 1
                        changed = True
                        if actual != tdir:
                            stats["dirs"].append(f"{md.relative_to(vault)}: {tdir} → {actual}")
                        else:
                            stats["dirs"].append(f"{md.relative_to(vault)}: {tfile} → {real_name}")
                    else:
                        stats["ok"] += 1
                    continue
            # 目录也不存在：尝试仅按 alt/数字在同级 assets 里找
            if assets_dir.is_dir():
                cands = [d for d in assets_dir.iterdir() if d.is_dir()]
                if alt:
                    for d in cands:
                        if (d / alt.strip()).exists() and alt.strip().lower().endswith(IMG_EXT):
                            new_tgt = str(Path(tgt.replace("\\", "/")).parent.parent / d.name / alt.strip()).replace("\\", "/")
                            new_text = new_text.replace(whole, whole.replace(tgt, new_tgt))
                            stats["rewritten"] += 1
                            changed = True
                            stats["dirs"].append(f"{md.relative_to(vault)}: {tdir} → {d.name}")
                            break
                    else:
                        stats["missing_frames"] += 1
                        if drop_missing:
                            new_text = new_text.replace(whole + "\n", "")
                            stats["dropped"] += 1
                            changed = True
                else:
                    stats["missing_frames"] += 1
                    if drop_missing:
                        new_text = new_text.replace(whole + "\n", "")
                        stats["dropped"] += 1
                        changed = True
                continue
            stats["missing_frames"] += 1
            if drop_missing:
                new_text = new_text.replace(whole + "\n", "")
                stats["dropped"] += 1
                changed = True
        if changed and apply:
            md.write_text(new_text, encoding="utf-8")
    return stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", required=True, help="vault 根目录")
    ap.add_argument("--apply", action="store_true", help="真正写盘（默认 dry-run）")
    ap.add_argument("--drop-missing", action="store_true",
                    help="删除引用不存在帧的 embed 行")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()
    vault = Path(args.vault)
    stats = fix_vault(vault, args.apply, args.drop_missing)
    stats["dirs"] = stats["dirs"][:20]
    mode = "APPLY" if args.apply else "DRY-RUN"
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    else:
        print(f"[{mode}] {vault}")
        print(f"  笔记 {stats['notes']} | embed {stats['embeds']} | 已有效 {stats['ok']}")
        print(f"  路径重写 {stats['rewritten']} | 真缺帧 {stats['missing_frames']}"
              f" | 已删坏行 {stats['dropped']}")
        for d in stats["dirs"]:
            print(f"    · {d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
