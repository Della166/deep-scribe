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
from collections import Counter, defaultdict
from contextlib import contextmanager
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

# Add scripts dir to path
PROJECT_DIR = Path(__file__).parent
SCRIPTS_DIR = PROJECT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from generate_note import STEP_CUE_SECONDS, load_env, call_deepseek, parse_srt  # type: ignore
from step_index import build_step_index, resolve_video_source

# 纯音频课堂录音（北电进修班等）：可生成笔记但无帧可抽
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".aac", ".flac"}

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
STEP_INSTRUCTIONS = """
本次先写操作步骤，图片由后续程序从视频核验并插入。不要生成图片引用、图注或截图占位。
让中文读者和读取本笔记的 AI 都能独立复现。每组演示先说明目标、所需工具或材料和起始状态。
软件课说明所在窗口、面板和当前选择的对象；实物或其他流程说明材料、部位、位置及前一步结果。
每组实际演示按操作顺序写成 Markdown 编号列表，每步单独一行，形如
1. [MM:SS] 写明针对哪个对象、执行什么动作、使用什么参数，以及如何判断这一步完成。
保留原课的教学深度。每组步骤前交代上一步留下什么、现在要解决什么；步骤后按讲师实际讲解写选择理由、两个易混对象的区别、可观察的检查方法、示范过的排错或修正。术语在首次影响操作时说明它在本例里的作用。
有明确依据时，把快速菜单的入口、展开、指向选项、确认生效分开写，说明高亮与参数已改变各能看出什么。拖拽写明选择模式、拖的是整个对象还是一个点、从哪个视图的哪个部位拖往哪里，以及在哪个视图检查结果。
同一节里多个例子或不同对象上的同一操作要保留各自的差异。缺少的信息集中说清一次，避免小结和术语表反复抄同一句。所有细节均需能追溯到本次输入，只有已知的操作才展开。
直接写出对象和参数的名称，不以“这里”“那个”代替。实体操作用实物名称或部位，不套用软件按钮。
直接复制这一操作所在短字幕分组的时间戳（含小时则保留 [H:MM:SS]）；跨组连续操作分别标注，不要推测秒数。
把界面单个菜单项、按钮或参数的准确名称放在一对反引号中；讲师也使用了译名时，可在括号内注明。
参数调整要写明参数名、原值和新值（含单位）。只说了新值就注明“原值未说明”。
讲师明确执行的操作才写成步骤。“例如”“也可以”等仅口述的做法另作“口述示例”说明。
能从讲师陈述确定的操作结果写成可观察的检查点。缺少复现所需的信息时在本步标注“字幕未说明”。
字幕没有明确控件名时用普通文字说明动作。不可用常见软件默认值代填，也不要声称已看见画面、鼠标或结果。
概念、原理或讨论仍用普通段落。非软件演示有确切画面依据时由后续程序配图，其余保留可复现的文字。"""

# A filename is only a tie-breaker. Exclude promotional calls and require
# distinct actions close together in the actual lesson transcript.
PROCEDURAL_TITLE = re.compile(r"实操|实训|操作演示|制作|建模|烹饪|装配|合成|虚幻引擎|操作教程|"
                              r"\b(?:workshop|walkthrough|tutorial|photoshop|blender|excel)\b", re.I)
# Count a direction to edit the mesh, not an embedded topic such as “为什么增加面数”.
SCULPT_FACE_COUNT = (r"(?:^|[，,。；;]\s*|(?:你可以|我们|现在|先|然后|接着|再)\s*)"
                     r"(?:增加|减少|加|减)(?:一点|点)?(?:网格)?面数(?=$|[\s，,。；;！!])")
UI_CONTEXT = re.compile(SCULPT_FACE_COUNT + r"|材质球|雕刻笔刷|推平工具|"
                        r"按钮|面板|图层|菜单|工具栏|对话框|蓝图|节点|快捷键|命令行|选项卡|工作表|"
                        r"文件夹|终端|单元格|时间线|视窗|画布|贴图|渲染|复选框|(?<![a-z])uv(?![a-z])|\b(?:button|panel|layer|menu|tab|"
                        r"toolbar|cell|dialog|node|terminal|checkbox|timeline|viewport|folder)\b", re.I)
SEQUENCE = re.compile(r"第[一二三四五六七八九十\d]+步|首先|然后|接着|下一步|先(?=把|将|打开|点击|选)|再(?=把|将|打开|点击|选)|"
                      r"\b(?:first|next|then|finally|step (?:one|two|\d+))\b", re.I)
CTA = re.compile(r"(?:点击|点个|按下|打开|订阅|关注).{0,8}(?:关注|订阅|点赞|小铃铛|收藏本视频)|"
                 r"\b(?:click|hit|press|tap)\s+(?:the\s+)?(?:like|subscribe|notification bell)\b", re.I)
IMPERATIVE = re.compile(
    r"(?:^|[.!?。！？;；]\s*|\b(?:then|next|first|now|finally)[, ]+)\s*"
    r"(?:open|type|click|check|select|choose|drag|press|save|export|insert|run)\s+"
    r"(?!problems?\b|questions?\b|issues?\b)(?:the\s+|a\s+|an\s+)?([\w-]+(?: [\w-]+){0,2})", re.I)
NAMED_CLICK = re.compile(r"(?:点击|单击|双击|勾选)\s*[「『“\x22`]?([\u3400-\u9fffA-Za-z0-9_-]{1,16}?"
                         r"(?:按钮|选项卡|菜单|选项)|[A-Za-z][\w-]{2,40})", re.I)
# Count action families, so repeating the same instruction does not promote a lecture.
UI_ACTIONS = (
        r"点击|单击|双击|右键|勾选|\b(?:click|tap|check)\b",
        r"选择|选中|切换|换(?:个|成|上)?材质球|\b(?:select|switch|choose)\b",
        r"打开|展开|新建|创建|\b(?:open|expand|create)\b",
        r"拖动|拖拽|拖入|移动到|\b(?:drag|drop|move)\b",
        r"输入|键入|复制|粘贴|按下|\b(?:type|copy|paste|press|enter)\b",
        SCULPT_FACE_COUNT + r"|调至|调成|设置为|设为|修改为|调整|缩放|打平|\b(?:set|adjust|resize|flatten)\b",
        r"导入|加载|插入|\b(?:import|load|insert)\b",
        r"运行|执行命令|渲染|导出|保存|\b(?:run|render|export|save)\b",
        r"撤销|删除|删掉|删了|隐藏|\b(?:undo|delete|hide)\b",
        r"(?:画|刻)(?:出|上|一下)?(?:这个|这些)?(?:纹理|凹槽|木纹)",
)
PHYSICAL_ACTIONS = (
        r"量取|称取|测量|标记|\b(?:measure|weigh|mark)\b",
        r"剪开|剪下|切开|切成|切片|裁剪|折叠|对折|\b(?:cut|slice|trim|fold)\b",
        r"倒入|加入锅中|放入|取出|\b(?:pour|place|remove)\b",
        r"搅拌|搅匀|揉成|加热|煮沸|\b(?:mix|stir|knead|heat|boil)\b",
        r"对齐|对准|卡入|固定|拧紧|旋紧|装上|\b(?:align|fasten|tighten|attach)\b",
        r"涂抹|涂上|刷上|缝合|焊接|按压|\b(?:apply|brush|sew|weld|compress)\b",
)
WORKFLOW_ACTIONS = (
        r"列出|列举出|写下|填写|\b(?:list out|write down|fill in)\b",
        r"记录下来|抄录|标注|排序|分成几组|归类|\b(?:classify|categorize|rank|sort)\b",
        r"逐项检查|逐项核对|打勾|打分|\b(?:cross-check|tick off|score each)\b",
)
DEMO_ACTIONS = [re.compile(p, re.I) for p in UI_ACTIONS + PHYSICAL_ACTIONS + WORKFLOW_ACTIONS]


def procedural_lesson(video: Path, srt: Path) -> bool:
    """Find a sequence of distinct operations in a contiguous 90-second window."""
    recent = []
    title_hint = bool(PROCEDURAL_TITLE.search(str(video)))
    for group in parse_srt(srt, STEP_CUE_SECONDS).splitlines():
        clock, _, text = group.partition("] ")
        if not text:
            continue
        timecode = 0
        for component in clock.lstrip("[").split(":"):
            timecode = timecode * 60 + int(component)
        text = CTA.sub("", text)
        actions = {i for i, pattern in enumerate(DEMO_ACTIONS) if pattern.search(text)}
        has_ui, ordered = bool(UI_CONTEXT.search(text)), bool(SEQUENCE.search(text))
        targets = {m[1].lower() for p in (NAMED_CLICK, IMPERATIVE) for m in p.finditer(text)}
        if not (actions or has_ui or ordered or targets):
            continue
        recent = [item for item in recent if timecode - item[0] <= 90]
        recent.append((timecode, actions, has_ui, ordered, targets))
        distinct = set().union(*(item[1] for item in recent))
        named_actions = set().union(*(item[4] for item in recent))
        ui = any(item[2] for item in recent)
        if ui and len(named_actions) >= 2:
            return True
        if len(distinct) < 2:
            continue
        sequence = any(item[3] for item in recent)
        # English verbs such as "open" and "choose" often introduce commentary;
        # require a concrete imperative or Chinese demonstration phrasing as well.
        enacted = bool(named_actions or re.search(r"[\u3400-\u9fff]", text))
        if ui and enacted and (len(distinct) >= 3 or sequence or title_hint):
            return True
        # Physical actions (measuring, folding, fastening…) provide an alternative
        # to UI vocabulary. Generic choices or conceptual "next steps" do not.
        hands_on = {i for i in distinct if i >= len(UI_ACTIONS)}
        if sequence and hands_on and (len(distinct) >= 3 or len(hands_on) >= 2):
            return True
        if title_hint and sequence and 0 in distinct:
            return True
    return False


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
    elif p.suffix.lower() in [".mp4", ".mov", ".mkv", ".webm", ".avi", ".ts"]:
        return {"kind": "video", "path": p}
    elif p.suffix.lower() in AUDIO_EXTS:
        # 纯音频课堂录音（北电进修班）：无帧可抽，按 lesson 走 --skip-frames 路径
        return {"kind": "video", "path": p, "audio": True}
    elif p.suffix.lower() == ".srt":
        return {"kind": "srt", "path": p}
    else:
        raise ValueError(f"Unsupported input: {input_str}")


def safe_note_stem(video: Path) -> str:
    return re.sub(r"[^\w\-]+", "_", video.stem)[:80]


def lesson_outputs(videos: list[Path], source_root: Path, output_root: Path) -> dict[Path, Path]:
    """Preserve unambiguous flat notes and give collisions separate lesson locations."""
    counts = Counter(safe_note_stem(v).casefold() for v in videos)
    local_counts = Counter((v.parent, safe_note_stem(v).casefold()) for v in videos)
    old_sources = {}
    result = {}
    for v in videos:
        stem = safe_note_stem(v)
        key = stem.casefold()
        flat = output_root / f"{stem}.md"
        nested = output_root / v.parent.relative_to(source_root)
        if counts[key] == 1:
            result[v] = nested if (nested / flat.name).is_file() else output_root
            continue
        if flat not in old_sources:
            old_sources[flat] = None
            if flat.is_file():
                with flat.open(encoding="utf-8-sig", errors="replace") as f:
                    header = f.read(8192)
                match = re.search(r"^video:\s*(.+?)\s*$", header, re.MULTILINE)
                if match:
                    value = match[1].strip()
                    if value.startswith('"') and "\\\\" in value:
                        try:
                            value = json.loads(value)
                        except ValueError:
                            pass
                    path = Path(value.strip("\"'"))
                    old_sources[flat] = (source_root / path).resolve()
        if old_sources[flat] == v.resolve():
            result[v] = output_root
        elif local_counts[(v.parent, key)] > 1 or nested == output_root:
            result[v] = nested / v.name
        else:
            result[v] = nested
    return result


def local_sidecar(video: Path, suffix: str) -> Path | None:
    directories = (("字幕", "英文字幕", "subtitles") if suffix == ".srt"
                   else ("课件", "slides", "ppt"))
    name = video.with_suffix(suffix).name
    if (video.parent / name).is_file():
        return video.parent / name
    matches = [video.parent / d / name for d in directories if (video.parent / d / name).is_file()]
    return matches[0] if len(matches) == 1 else None


def scan_folder(folder: Path, step_frames: bool = False) -> list[dict]:
    """Match adjacent lesson materials first; only use distant matches when unique."""
    videos = []
    sidecars = defaultdict(list)
    for parent, directories, files in os.walk(folder):
        directories[:] = [d for d in directories if "$RECYCLE" not in d and "_tmp" not in d]
        for name in files:
            p = Path(parent) / name
            suffix = p.suffix.lower()
            if suffix in {".srt", ".pptx"}:
                sidecars[(p.stem.casefold(), suffix)].append(p)
            elif suffix in (AUDIO_EXTS | {".mp4", ".mov", ".mkv", ".avi", ".webm", ".ts"}):
                videos.append(p)
    counts = Counter(v.stem.casefold() for v in videos)

    def paired(video: Path, suffix: str) -> Path | None:
        local = local_sidecar(video, suffix)
        if local:
            return local
        key = video.stem.casefold()
        matches = sidecars[(key, suffix)]
        return matches[0] if counts[key] == len(matches) == 1 else None

    lessons = []
    for video in sorted(videos):
        name = video.stem.lower()
        if any(k in name for k in ("workshop", "walkthrough", "tutorial")):
            vtype = "workshop"
        elif "office" in name or "optional" in name:
            vtype = "office-hours"
        else:
            vtype = "lesson"
        lessons.append({"video": video, "srt": paired(video, ".srt"), "ppt": paired(video, ".pptx"),
                        "type": vtype, "name": video.stem})
    paired_subtitles = {item["srt"] for item in lessons}
    for (stem, suffix), paths in sidecars.items():
        if suffix != ".srt":
            continue
        for path in paths:
            if path not in paired_subtitles:
                lessons.append({"video": path, "srt": path, "ppt": local_sidecar(path, ".pptx"),
                                "type": "lesson", "name": path.stem})
    return lessons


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
        # Long videos (60-90+ min) on network drives can need 20-40 min for
        # scene-detection frame extraction; 900s was too short and silently
        # produced 0-frame notes.
        result = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=3600, encoding="utf-8")
    except subprocess.TimeoutExpired:
        return []

    if result.returncode != 0:
        return []

    frames_dir = work_dir / "frames"
    if not frames_dir.exists():
        return []

    frame_info = []
    for line in result.stdout.split("\n"):
        m = re.search(r"frames[/\\](frame_\d+\.jpg).*\(t=(\d+:\d{2}(?::\d{2})?)(?=[,)])", line)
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
        note_stem = meta.get("note_stem", "")
        assets_prefix = f"assets/{note_stem}-assets" if note_stem else "assets"
        for f in frames:
            parts.append(f"| {f['file']} | [{f['timestamp']}] | `{assets_prefix}/{f['file']}` |")
        parts.append("")

    parts += [
        "# 视频字幕（口播全文，带 [MM:SS] 时间戳）",
        srt_text, "",
        "# 任务",
        "基于上面素材，生成一份**超级详细 + 详略得当**的学习笔记。",
        "若字幕原文为非中文外语（英/日/西等）：按系统消息的「原文+中文」逐段对照格式输出，⚠️ 深度必须和纯中文笔记完全一致——每个技术点、案例、数据、步骤、讲师故事全部保留，宁多勿少；排版不用「原文/翻译」标签，直接并排两列（表格或分段）；若为中文：输出纯中文笔记。",
        "严格遵循系统消息里定义的百度网盘图文笔记风格。",
        "英文术语保留原文（LLM Judge / RAG / Few-shot 等）。",
        "⚠️ 隐私保护：所有真实姓名（讲师、学员、投稿人等）一律用化名（如'讲师'、'某同学A'、'某同学B'）替代，绝不出现任何真实姓名。",
        "⚠️ 操作步骤完整性（极重要）：视频中演示的所有操作步骤/流程/教程，必须一字不漏地完整记录，一步都不能省略！包括：按钮名称、菜单路径、快捷键、参数设置值、AI提示词原文、工具名称、网页地址等每个细节。读者照着笔记必须能完整复现整个操作流程。",
        "末尾必须有：📊 知识小结表 + 💬 关键金句 + 📚 关键术语对照。",
        ("⚠️ 必须嵌入所有视频帧。嵌入语法严格使用行内图片格式：`![frame_0001.jpg](嵌入路径列的值)`，"
         "例如 `![frame_0001.jpg](assets/xxx-assets/frame_0001.jpg)`。"
         "禁止写成 `![...][...]` 引用式语法（Obsidian 无法解析），禁止省略嵌入路径。"
         if frames else "没有视频帧，跳过截图嵌入。"),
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


PODCAST_SEG_SIZE = 12_000   # 每段详记的字符窗口（≈6-10 分钟节目；窗口越小单段细节越足）


def _split_segments(srt_text: str, size: int) -> list[str]:
    """按行边界切段，避免切碎时间戳行。"""
    segs: list[str] = []
    cur: list[str] = []
    n = 0
    for ln in srt_text.split("\n"):
        cur.append(ln)
        n += len(ln) + 1
        if n >= size:
            segs.append("\n".join(cur))
            cur, n = [], 0
    if cur:
        segs.append("\n".join(cur))
    return segs


def _seg_section(content: str, name: str) -> str:
    """从分段输出里取 `### <name>` 到下一个 ### 之间的正文（容错：取不到返回空）。"""
    m = re.search(rf"###\s*{re.escape(name)}\s*\n(.*?)(?=\n###\s|\Z)",
                  content, re.S)
    return m.group(1).strip() if m else ""


def generate_podcast_note(srt_text: str, meta: dict, output: Path) -> dict:
    """播客访谈「分段详记拼装」（标准：不要框架、不要逐字稿，
    要海量细节的重组详记）。

    架构：字幕按 ~30k 字切段 → 每段独立写成高密度详记（含本段金句/实体表/
    小结，prompt=podcast_segment_minutes.md）→ 各段小结喂给全局组装器
    （prompt=podcast_interview_system.md）产出头部与索引层 → 直接拼装落盘。
    细节不再经过任何全局压缩步骤——这是 v1「框架感」的病根。"""
    env = load_env()
    t0 = time.time()
    show = Path(str(meta.get("video", ""))).parent.name
    seg_sys = (SCRIPTS_DIR / "prompts" /
               "podcast_segment_minutes.md").read_text(encoding="utf-8")
    segs = _split_segments(srt_text, PODCAST_SEG_SIZE)
    print(f"    [podcast-v2] {len(srt_text)} chars → {len(segs)} 段详记",
          flush=True)

    bodies, summaries = [], []
    for i, seg in enumerate(segs, 1):
        usr = (f"# 访谈字幕片段 {i}/{len(segs)}（约 {len(seg)} 字，"
               f"时间范围见首尾时间戳）\n\n{seg}")
        content, _ = call_deepseek(
            api_key=env.get("DEEPSEEK_API_KEY"),
            system_prompt=seg_sys, user_prompt=usr,
            temperature=0.3, max_tokens=16000)
        summary = _seg_section(content, "本段小结")
        if summary:
            summaries.append(f"### 第 {i} 段小结\n{summary}")
        # 正文保留详记+金句+实体（去掉小结，小结进全局层）
        body = re.sub(r"###\s*本段小结.*?(?=\n###\s|\Z)", "", content,
                      flags=re.S).strip()
        bodies.append(f"## 第 {i} 段（共 {len(segs)} 段）\n\n{body}")
        print(f"    [seg {i}/{len(segs)}] {len(content)} chars", flush=True)

    glob_sys = (SCRIPTS_DIR / "prompts" /
                "podcast_interview_system.md").read_text(encoding="utf-8")
    glob_usr = (f"# 节目：{show}\n# 本期标题：{meta.get('title','')}\n\n"
                + "\n\n".join(summaries))
    header, _ = call_deepseek(
        api_key=env.get("DEEPSEEK_API_KEY"),
        system_prompt=glob_sys, user_prompt=glob_usr,
        temperature=0.3, max_tokens=8000)

    fm = ("---\n"
          f"title: \"{meta.get('title', '')}\"\n"
          f"podcast: \"{show}\"\n"
          "type: podcast_interview\n"
          "source: local\n"
          f"segments: {len(segs)}\n"
          f"srt_chars: {len(srt_text)}\n"
          "---\n\n")
    title = f"# 【{show}】{meta.get('title', '')}\n\n"
    doc = (fm + title + header.strip() + "\n\n---\n\n"
           + "\n\n---\n\n".join(bodies) + "\n")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(doc, encoding="utf-8")
    return {"output": str(output),
            "lines": doc.count("\n") + 1,
            "chars": len(doc),
            "elapsed": round(time.time() - t0, 1),
            "frames": 0}


def generate_note(srt_path: Path, ppt_path: Optional[Path],
                  frames: list[dict], meta: dict,
                  output: Path, prompt_path: Path = PROMPT_LESSON) -> dict:
    """Generate a complete note via DeepSeek.

    播客（路径含「播客」）一律走 v2 分段详记拼装（generate_podcast_note），
    不再走全局压缩合成——细节保真的结构性保证。其余类型照旧。"""
    srt_text = parse_srt(srt_path, STEP_CUE_SECONDS) if meta.get("step_frames") else parse_srt(srt_path)
    ppt_text = parse_ppt(ppt_path) if ppt_path and ppt_path.exists() else None

    if not meta.get("step_frames") and ("播客" in str(srt_path) or "播客" in str(meta.get("video", ""))):
        return generate_podcast_note(srt_text, meta, output)

    system_prompt = prompt_path.read_text(encoding="utf-8")
    if meta.get("step_frames"):
        system_prompt += "\n" + STEP_INSTRUCTIONS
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


def sanitize_note(note_path: Path) -> dict:
    """机械消毒 enhance 阶段 LLM 偶发回显缺陷（2026-09-05 质检实证 5 例）。

    只做确定性修复，模糊情况仅告警:
    0. <think> 思维链残留（2026-09-07 QC 实证 1 例绕过调用层剥离）→ 成对删/未闭合截尾
    0.5 正文整体被裹进 ```markdown 围栏（enhance 回显包裹）→ 拆掉首行围栏
    1. 反引号包裹的图片嵌入行 → 解开（Obsidian 不渲染）
    2. frontmatter 之前的围栏行/对话残留（首 5 行内出现 --- 才动）→ 删到 ---
    3. 尾部孤立围栏（删除后围栏总数变偶 = 确实无配对）→ 删除
    4. 消毒后围栏数仍为奇数 → 只告警，正文中间的孤立围栏不自动删
    """
    content = note_path.read_text(encoding="utf-8")
    fixes: list[str] = []

    if "<think>" in content:
        new = re.sub(r"<think>.*?</think>\s*", "", content, flags=re.S)
        if "<think>" in new:  # 未闭合残段 = 流中断产物，截尾
            new = re.sub(r"<think>.*$", "", new, flags=re.S)
        content = new
        fixes.append("strip_think")

    new, n = re.subn(r"^`(!\[[^\n]*\))`$", r"\1", content, flags=re.M)
    if n:
        content = new
        fixes.append(f"unwrap_embeds={n}")

    lines = content.splitlines()
    # enhance 回显把整篇（含 frontmatter）裹进 ```markdown 围栏:
    # 首个非空行是围栏 + 40 行内出现 --- 开头 = 包裹层，拆掉让 frontmatter 归位
    body = next((i for i, l in enumerate(lines) if l.strip()), None)
    if (body is not None and lines[body].strip().startswith("```")
            and any(l.strip() == "---" for l in lines[body + 1:body + 41])):
        lines.pop(body)
        fixes.append("unwrap_markdown_fence")
    if lines and lines[0].strip() != "---":
        for i in range(1, min(5, len(lines))):
            if lines[i].strip() == "---":
                fixes.append(f"strip_prefix={i}")
                lines = lines[i:]
                break
    while lines and lines[-1].strip() in ("```", "```markdown"):
        rest = sum(1 for l in lines[:-1] if l.strip().startswith("```"))
        if rest % 2 == 0:  # 尾围栏无配对，删除后总数归偶
            lines.pop()
            fixes.append("drop_tail_fence")
        else:
            break

    fences = sum(1 for l in lines if l.strip().startswith("```"))
    if fences % 2 == 1:
        # 游离围栏确定性修复（2026-09-10 批扫 878 篇实证 34 例）:
        # 末道围栏后无内容/首行是水平线或散文开头 → 删游离行；
        # 后面是真代码/公式 → 在 EOF 补闭合。
        fence_idx = [i for i, l in enumerate(lines)
                     if l.strip().startswith("```")]
        last = fence_idx[-1]
        after = [l.strip() for l in lines[last + 1:] if l.strip()]
        if (not after or after[0] == "---"
                or after[0].startswith(("#", "-", "|", ">", "**"))):
            lines.pop(last)
            fixes.append("drop_stray_fence")
        else:
            lines.append("```")
            fixes.append("close_tail_fence")
        fences = sum(1 for l in lines if l.strip().startswith("```"))
    if fixes:
        note_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"fixes": fixes, "odd_fences": fences % 2 == 1}


# ============================================================
# STEP 5: Process single video
# ============================================================

@contextmanager
def claim_output(note: Path):
    """OS-released lock shared by all local workers, including after a crash."""
    key = hashlib.sha256(os.path.normcase(str(note.resolve())).encode()).hexdigest()
    directory = Path(tempfile.gettempdir()) / "video-notes-locks"
    directory.mkdir(exist_ok=True)
    with (directory / key).open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
        else:
            yield True


def publish_new(draft: Path, final: Path):
    """Atomically publish without replacing a file another writer has just created."""
    if os.name == "nt":
        draft.rename(final)  # Windows rename fails if the destination exists.
    else:
        os.link(draft, final)
        draft.unlink()


def publish_step_pair(note: Path, draft: Path, source: dict, payload: dict | None = None):
    """Publish the verified pair, or finish this worker's interrupted publication."""
    index = note.with_suffix(".steps.json")
    receipt = note.with_suffix(".steps-publishing")
    if payload is not None:
        if index.exists() or receipt.exists():
            raise FileExistsError(f"step index or pending publication already exists: {index}")
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        temp = note.with_suffix(".index-pending")
        temp.write_text(serialized, encoding="utf8")
        publish_new(temp, receipt)
    else:
        serialized = receipt.read_text(encoding="utf8")
        payload = json.loads(serialized)
        text = draft.read_text(encoding="utf8")
        digest = hashlib.sha256(text.encode("utf8")).hexdigest()
        if (payload.get("note") != note.name or payload.get("source_video") != source
                or payload.get("markdown_sha256_lf_utf8") != digest):
            raise ValueError("interrupted publication belongs to a different note or source")
        for record in (*payload["figures"], *payload.get("review_candidates", [])):
            image = (note.parent / record["file"]).resolve()
            if (not image.is_relative_to(note.parent.resolve()) or not image.is_file()
                    or hashlib.sha256(image.read_bytes()).hexdigest() != record["image_sha256"]):
                raise ValueError("illustration changed since step index was prepared")
    if index.exists():
        if index.read_text(encoding="utf8") != serialized:
            raise FileExistsError(f"unrelated step index already exists: {index}")
    else:
        temp = note.with_suffix(".index-pending")
        temp.write_text(serialized, encoding="utf8")
        publish_new(temp, index)
    index_stat = index.stat()
    try:
        publish_new(draft, note)
    except FileExistsError:
        # An editor can create a manual note without joining our lock. Unpublish
        # only our unchanged index, leaving the competing note and its edits alone.
        if (index.is_file() and os.path.samestat(index_stat, index.stat())
                and index.read_text(encoding="utf8") == serialized):
            index.unlink()
        receipt.unlink(missing_ok=True)
        raise
    receipt.unlink()
    return index


def checked_step_draft(draft: Path, subtitles: str) -> str:
    from step_validation import repair_step_anchors, validate_step_markdown

    text = draft.read_text(encoding="utf8")
    repaired = repair_step_anchors(text, subtitles)
    validate_step_markdown(repaired, subtitles)
    if repaired != text:
        draft.write_text(repaired, encoding="utf8")
    return repaired


def process_video(video: Path, srt: Optional[Path], ppt: Optional[Path],
                  vtype: str, output_dir: Path,
                  skip_frames: bool = False, skip_enhance: bool = False,
                  progress_prefix: str = "", custom_prompt: Optional[str] = None,
                  skip_realign: bool = False, step_frames: bool = False) -> dict:
    final = output_dir / (safe_note_stem(video) + ".md")
    with claim_output(final) as claimed:
        if final.is_file():
            return {"status": "skipped", "reason": "existing Markdown"}
        if not claimed:
            return {"status": "error", "error": "another worker is producing this note; retry later"}
        return _process_video(video, srt, ppt, vtype, output_dir, skip_frames, skip_enhance,
                              progress_prefix, custom_prompt, skip_realign, step_frames)


def _process_video(video: Path, srt: Optional[Path], ppt: Optional[Path],
                  vtype: str, output_dir: Path,
                  skip_frames: bool = False, skip_enhance: bool = False,
                  progress_prefix: str = "",
                  custom_prompt: Optional[str] = None,
                  skip_realign: bool = False, step_frames: bool = False) -> dict:
    """Full pipeline for one video."""
    name = video.stem
    print(f"{progress_prefix}[{name[:50]}] type={vtype}")

    # Need SRT — try to find alongside
    if not srt or not srt.is_file():
        srt = local_sidecar(video, ".srt")
    if not srt:
        return {"status": "error", "error": "no SRT found"}

    # Output paths
    safe_name = safe_note_stem(video)
    note_path = output_dir / f"{safe_name}.md"
    assets_dir = output_dir / "assets" / f"{safe_name}-assets"
    try:
        use_steps = step_frames or procedural_lesson(video, srt)
    except (OSError, UnicodeError) as exc:
        return {"status": "error", "error": f"cannot read lesson subtitles: {exc}"}
    # Only publish the final Markdown after checking the generated instructions.
    draft = note_path.with_suffix(f".steps-{STEP_CUE_SECONDS}s-pending" if use_steps else ".note-pending")
    can_illustrate = not skip_frames and video.suffix.lower() not in (AUDIO_EXTS | {".srt"})
    if use_steps:
        print(f"{progress_prefix}  numbered instructions ({'video evidence enabled' if can_illustrate else 'text only'})")
    # Phase 1: Frame extraction (if workshop/tutorial and not skipped)
    frames = []
    if can_illustrate and not use_steps and vtype in ["workshop", "tutorial", "lesson"]:
        # Per-video work dir: concurrent workers sharing one _tmp_watch dir
        # race — one worker's rmtree deletes the other's in-progress frames,
        # silently producing 0-frame notes (long videos = bigger race window).
        work_dir = output_dir / f"_tmp_watch_{safe_name}"
        print(f"{progress_prefix}  extracting frames...", end=" ", flush=True)
        frames = extract_frames(video, work_dir, max_frames=25)
        if frames:
            assets_dir.mkdir(parents=True, exist_ok=True)
            frames_src = work_dir / "frames"
            # 只保留真正复制成功的帧——否则 /watch stdout 里出现但磁盘上没落
            # 盘的帧名会进 LLM 的帧清单表，造成 broken image 引用。
            copied: list[dict] = []
            for fi in frames:
                src = frames_src / fi["file"]
                if src.exists():
                    shutil.copy2(src, assets_dir / fi["file"])
                    copied.append(fi)
            frames = copied
            print(f"{len(frames)} frames")
        else:
            print("0 frames (skip)")
        shutil.rmtree(work_dir, ignore_errors=True)

    # Phase 2: Generate note
    source = resolve_video_source(video)
    meta = {
        "title": name.replace("%3a", ":").replace("_", " "),
        "video": source["path"],
        "type": vtype,
        "source": "local",
        "note_stem": safe_name,
    }
    if use_steps:
        meta["step_frames"] = True
    prompt_path = Path(custom_prompt) if custom_prompt else (
        PROMPT_WORKSHOP if vtype == "workshop" else PROMPT_LESSON)
    # 播客访谈走专属 prompt（访谈要求细节全保留，
    # 课程 prompt 的学习目标/下节课预告/化名规则对访谈全是错配）；
    # 路径含「播客」即命中
    if not custom_prompt and not use_steps and "播客" in str(video):
        prompt_path = SCRIPTS_DIR / "prompts" / "podcast_interview_system.md"

    if use_steps:
        from step_validation import validate_step_markdown

        grouped_subtitles = parse_srt(srt, STEP_CUE_SECONDS)
        if note_path.with_suffix(".steps-publishing").is_file():
            try:
                verified = draft.read_text(encoding="utf-8")
                validate_step_markdown(verified, grouped_subtitles)
                index_path = publish_step_pair(note_path, draft, source)
                count = len(json.loads(index_path.read_text(encoding="utf8"))["figures"])
                return {"status": "ok", "output": str(note_path), "steps_index": str(index_path),
                        "frames": count, "reason": "resumed verified publication"}
            except (ValueError, KeyError, OSError) as exc:
                return {"status": "error", "error": f"cannot resume step publication: {exc}"}
        if draft.is_file():
            try:
                checked_step_draft(draft, grouped_subtitles)
            except ValueError:
                draft.replace(draft.with_suffix(".invalid-draft"))
    if use_steps and draft.is_file() and draft.stat().st_size:
        print(f"{progress_prefix}  resuming step illustrations from existing draft")
        r = {"output": str(note_path), "elapsed": 0}
    else:
        print(f"{progress_prefix}  generating note...", end=" ", flush=True)
        try:
            for attempt in range(2 if use_steps else 1):
                r = generate_note(srt, ppt, frames, meta, draft, prompt_path)
                if not use_steps:
                    break
                try:
                    checked_step_draft(draft, grouped_subtitles)
                    break
                except ValueError:
                    draft.replace(draft.with_suffix(".invalid-draft"))
                    if attempt:
                        raise
                    print("retrying: step timestamps or numbered actions failed validation", flush=True)
            print(f"{r['lines']} lines, {r['elapsed']}s")
        except Exception as e:
            print(f"FAILED: {e}")
            return {"status": "error", "error": str(e)[:200]}

    # Phase 3: Enhance (highlights + callouts)
    if not skip_enhance:
        print(f"{progress_prefix}  enhancing (highlights + callouts)...", end=" ", flush=True)
        try:
            er = enhance_note(draft)
            if er["status"] == "ok":
                print(f"{er['highlights']} highlights + {er['callouts']} callouts")
            else:
                print(f"{er.get('status')}: {er.get('reason', er.get('error', ''))[:50]}")
        except Exception as e:
            print(f"enhance failed: {e}")

    # Phase 3.5: 机械消毒（enhance LLM 偶发回显围栏/对话残留/反引号嵌入）
    try:
        sr = sanitize_note(draft)
        if sr["fixes"]:
            print(f"{progress_prefix}  sanitized: {', '.join(sr['fixes'])}")
        if sr["odd_fences"]:
            print(f"{progress_prefix}  WARN: odd fence count, manual check advised")
    except Exception as e:
        print(f"sanitize failed: {e}")

    if use_steps:
        try:
            # No pictures have been supplied to the writer. If it invents embeds,
            # keep the draft for inspection and let the next run regenerate it.
            try:
                unillustrated = checked_step_draft(draft, grouped_subtitles)
            except ValueError:
                draft.replace(draft.with_suffix(".invalid-draft"))
                raise
            if re.search(r"!\[|<img\b", unillustrated, re.IGNORECASE):
                draft.replace(draft.with_suffix(".unverified-draft"))
                raise ValueError("generated text contains an unverified image reference")
            evidence = {}
            count = 0
            if can_illustrate:
                from ground_course_frames import ground_note

                print(f"{progress_prefix}  checking frames against numbered steps...", flush=True)
                count = ground_note(draft, video, srt, evidence=evidence)
            final_text = draft.read_text(encoding="utf-8")
            if final_text.startswith("---\n") and source["basis"] in {"explicit_original", "mapped_original"}:
                header, boundary, main_text = final_text.partition("\n---\n")
                if boundary:
                    video_field = "video: " + json.dumps(source["path"], ensure_ascii=False)
                    header, changed = re.subn(r"(?m)^video:.*$", lambda _: video_field, header, count=1)
                    amended = (header if changed else header + "\n" + video_field) + boundary + main_text
                    if amended != final_text:
                        draft.write_text(amended, encoding="utf-8")
                        final_text = amended
            validate_step_markdown(final_text, grouped_subtitles)
            if note_path.is_file():
                return {"status": "skipped", "reason": "existing Markdown"}
            payload = build_step_index(note_path, final_text, source, evidence)
            try:
                index_path = publish_step_pair(note_path, draft, source, payload)
            except FileExistsError:
                if note_path.is_file():
                    return {"status": "skipped", "reason": "existing Markdown"}
                raise
            r.update(output=str(note_path), steps_index=str(index_path), frames=count, lines=final_text.count("\n") + 1,
                     chars=len(final_text))
            print(f"{progress_prefix}  {count} verified step illustrations")
        except Exception as e:
            print(f"{progress_prefix}  step verification failed: {e}")
            return {"status": "error", "error": str(e)[:200]}

    # Phase 3.6: 帧归位（OCR 截图内容，把串位的帧移回正确小节；默认开启，--skip-realign 关）
    # 子进程隔离：RapidOCR 模型崩溃/内存不拖累主管线；结果经 frame_ocr 缓存复用
    if not skip_realign and frames:
        print(f"{progress_prefix}  realigning frames (OCR)...", end=" ", flush=True)
        try:
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            pr = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "realign_frames.py"),
                 "--dir", str(output_dir), "--only", draft.name],
                capture_output=True, text=True, timeout=900,
                encoding="utf-8", errors="replace", env=env)
            moved = [ln for ln in (pr.stdout or "").splitlines() if "移动" in ln]
            print(moved[0].strip() if moved else "ok")
        except Exception as e:
            print(f"realign failed (non-fatal): {e}")

    if not use_steps:
        try:
            publish_new(draft, note_path)
        except FileExistsError:
            return {"status": "skipped", "reason": "existing Markdown"}
        r["output"] = str(note_path)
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
    ap.add_argument("--step-frames", action="store_true",
                    help="强制使用操作步骤配图；默认根据本课字幕自动判断")
    ap.add_argument("--skip-enhance", action="store_true",
                    help="Skip highlights + callouts")
    ap.add_argument("--skip-realign", action="store_true",
                    help="跳过帧归位（OCR 截图内容把串位帧归回正确小节；默认开启）")
    ap.add_argument("--skip-summary", action="store_true",
                    help="Skip knowledge summary (auto-included by prompt anyway)")
    ap.add_argument("--prompt", default=None,
                    help="Custom system prompt file (default: auto-select lesson/workshop)")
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
            "ppt": local_sidecar(v, ".pptx"), "type": "lesson", "name": v.stem,
        }]
    elif info["kind"] == "folder":
        print(f"📁 Scanning folder: {info['path']}")
        videos = scan_folder(info["path"], args.step_frames)
        print(f"   Found {len(videos)} videos\n")
    else:
        print(f"❌ Unsupported: {info}")
        return 1

    # Process each
    t0 = time.time()
    results = []
    outputs = (lesson_outputs([item["video"] for item in videos], info["path"], output_dir)
               if info["kind"] == "folder" else {})
    for i, v in enumerate(videos, 1):
        prefix = f"[{i}/{len(videos)}] "
        # 音频输入无帧可抽，无论 --skip-frames 与否都跳过抽帧
        item_skip_frames = args.skip_frames or (
            v["video"].suffix.lower() in AUDIO_EXTS)
        lesson_output = outputs.get(v["video"], output_dir)
        r = process_video(
            v["video"], v.get("srt"), v.get("ppt"), v["type"],
            lesson_output, item_skip_frames, args.skip_enhance, prefix,
            custom_prompt=args.prompt,
            skip_realign=args.skip_realign,
            step_frames=args.step_frames,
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
