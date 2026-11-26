"""Illustrate numbered software instructions using subtitle cues and visible UI labels."""
from __future__ import annotations

import re
import csv
import difflib
import io
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from step_context_frames import DRAG_ACTION


STEP = re.compile(r"^(\s*)(\d+)[.、)]\s*(.+)")
CLOCK = re.compile(r"\[(\d{1,3}:\d{2}(?::\d{2})?)\]")
CUE = re.compile(r"(\d+:\d+:\d+)[,.](\d{3})\s*-->\s*(\d+:\d+:\d+)[,.](\d{3})")
BLOCK = re.compile(r"^(?:[ \t]*\n)?[ \t]*<!-- step-frame -->[ \t]*\n"
                   r".*?^[ \t]*<!-- /step-frame -->[ \t]*(?:\n|\Z)", re.M | re.S)
ACTION = re.compile(r"点击|点选|单击|双击|右键|打开|勾选|选择|切换|展开|输入|设置|启用|拖动|调整|取消勾选|按下")
MENU_CHOICE = re.compile(r"(?:菜单|下拉|弹出列表)[^。；;\n]{0,40}(?:选择|选中|点选|点击|单击|切换)"
                         r"|(?:选择|点选|点击|单击)[^。；;\n]{0,30}(?:菜单项|下拉选项)")
NEGATIVE = re.compile(r"不要|不能|避免|并非|而不是|不要误|不点击")
GENERIC = {"ok", "cancel", "file", "edit", "view", "select", "open", "save",
           "确定", "取消", "文件", "打开", "视图", "选择", "编辑", "关闭", "工具", "设置"}
EN_UI = {"file", "edit", "view", "windows", "window", "tools", "rendering",
         "modify", "animation", "graph editors", "display", "help", "create",
         "perspective", "composition", "effect", "workspace", "transform"}
ZH_UI = {"文件", "编辑", "视图", "窗口", "工具", "渲染", "修改", "动画", "显示",
         "帮助", "创建", "透视", "效果", "合成", "工作区", "变换", "滤镜"}


def seconds(clock: str) -> int:
    value = 0
    for part in clock.split(":"):
        value = value * 60 + int(part)
    return value


def norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def read_cue_windows(srt: Path):
    cues = []
    for block in re.split(r"\n\s*\n", srt.read_text(encoding="utf-8-sig").strip()):
        match = CUE.search(block)
        if match:
            text = block[match.end():].split("\n", 1)
            if len(text) == 2:
                start = seconds(match[1]) + int(match[2]) / 1000
                end = seconds(match[3]) + int(match[4]) / 1000
                if end > start:
                    cues.append((start, end, text[1].strip()))
    return cues


def read_cues(srt: Path):
    return [(t, text) for t, _, text in read_cue_windows(srt)]


def targets(body: str):
    """Require a single named control. Never guess which one on a menu path to mark."""
    names = re.findall(r"`([^`\n]{2,48})`", body)
    if (len(names) != 1 or not ACTION.search(body) or NEGATIVE.search(body)
            or re.search(r"旁边|旁的|右侧的|左侧的|旁的小|旁侧", body)):
        return None
    label = norm(names[0])
    if label in GENERIC or not re.fullmatch(r"[\w][\w /-]{1,47}", label) or label.isdecimal():
        return None
    aliases = {label}
    gloss = re.search(re.escape("`" + names[0] + "`") + r"\s*[（(]([\u3400-\u9fff]{2,8})[）)]", body)
    if gloss and gloss[1] not in GENERIC:
        aliases.add(gloss[1])
    # Seeing a destination name in an unrelated application does not illustrate
    # an upload, download or submission. Require the transfer control itself.
    transfers = (("上传", "upload"), ("下载", "download"), ("提交", "submit"))
    for zh, en in transfers:
        if (zh in body or re.search(r"\b" + en + r"\b", body, re.I)) and not any(
                zh in alias or en in alias for alias in aliases):
            return None
    return names[0], aliases


def clear_auto_blocks(note, original, evidence):
    """Preserve manually reviewed figures and remove earlier automatic placements."""
    from step_context_frames import CONTEXT_BLOCK
    from step_index import IMAGE, WIKI_IMAGE

    reviewed = {}
    index = note.with_suffix(".steps.json")
    if note.suffix == ".md" and index.is_file():
        previous = json.loads(index.read_text(encoding="utf-8-sig"))
        for figure in previous.get("figures", []):
            record = figure.get("evidence", {})
            if (record.get("kind") not in {"human_reviewed_frame", "source_context"}
                    or not str(record.get("reviewed_observation") or "").strip()):
                continue
            relative = figure["file"]
            image = (note.parent / relative).resolve()
            if (not image.is_relative_to(note.parent.resolve()) or not image.is_file()
                    or hashlib.sha256(image.read_bytes()).hexdigest() != figure.get("image_sha256")):
                raise ValueError(f"已复核图片已变更，请核对后再处理：{relative}")
            reviewed[relative] = record
    if evidence is not None:
        evidence.update(reviewed)

    def keep_reviewed(match):
        images = []
        for line in match[0].splitlines():
            line = line.strip().removeprefix(">").strip()
            image, wiki = IMAGE.match(line), WIKI_IMAGE.match(line)
            if image or wiki:
                images.append(image[2] if image else wiki[1])
        if not any(path in reviewed for path in images):
            return ""
        if not all(path in reviewed for path in images):
            raise ValueError("同一图组含已复核和未复核图片，请分别放置后再处理。")
        return match[0]

    return CONTEXT_BLOCK.sub(keep_reviewed, BLOCK.sub(keep_reviewed, original))


def cue_times(cues, anchor, aliases):
    from generate_note import STEP_CUE_SECONDS

    # The model must copy the first actual cue's displayed timestamp. Reject a
    # fabricated timestamp even if the control happens to appear nearby.
    start = anchor // STEP_CUE_SECONDS * STEP_CUE_SECONDS
    bucket = [(t, norm(text)) for t, text in cues if start <= t < start + STEP_CUE_SECONDS]
    if not bucket or int(bucket[0][0]) != anchor:
        return []
    def mentioned(text, term):
        if term.isascii():
            return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text) is not None
        return term in text
    return [t for t, text in bucket
            if not NEGATIVE.search(text) and any(mentioned(text, term) for term in aliases)]


def reread_label(image, box, expected, executable):
    """Magnify a possible small English control. Only accept an exact second reading."""
    xs, ys = zip(*box)
    left, top = max(0, int(min(xs))-10), max(0, int(min(ys))-2)
    crop = image.crop((left, top, min(image.width, int(max(xs))+10), min(image.height, int(max(ys))+2)))
    crop = ImageOps.autocontrast(crop.convert("L")).resize((crop.width*4, crop.height*4), Image.Resampling.LANCZOS)
    data = io.BytesIO()
    crop.save(data, format="PNG")
    try:
        read = subprocess.run([executable, "stdin", "stdout", "-l", "eng", "--psm", "7", "tsv"],
                              input=data.getvalue(), capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    words = [w for w in csv.DictReader(read.stdout.decode("utf-8", "replace").splitlines(), delimiter="\t")
             if w.get("level") == "5" and w.get("text")]
    if (not words or norm(" ".join(w["text"] for w in words)) != expected
            or min(float(w["conf"]) for w in words) < 85):
        return None
    x0 = left + min(int(w["left"]) for w in words)/4
    y0 = top + min(int(w["top"]) for w in words)/4
    x1 = left + max(int(w["left"])+int(w["width"]) for w in words)/4
    y1 = top + max(int(w["top"])+int(w["height"]) for w in words)/4
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def locate(rows, label, size, image=None):
    visible = {norm(t) for _, t, confidence in rows if float(confidence) >= 0.75}
    # Desktop, file picker, and title cards may contain the same words as a menu.
    # Require other visible application chrome and exactly one text box for the label.
    if len(visible & (EN_UI | ZH_UI)) < 2 or visible & {"文件名", "file name:", "文件名(n):", "快速访问", "quick access"}:
        return None
    expected = norm(label)
    hits = [box for box, text, score in rows if norm(text) == expected and float(score) >= 0.88]
    # The pointer can obscure tiny characters. A fuzzy match only nominates a crop.
    # Check other plausible occurrences too, so duplicated labels remain ambiguous.
    if image is not None and expected.isascii() and len(expected) >= 4:
        possible = [box for box, text, score in rows if box not in hits and
                    difflib.SequenceMatcher(None, norm(text), expected).ratio() >= .78]
        executable = shutil.which("tesseract.exe" if os.name == "nt" else "tesseract")
        if not executable and os.name == "nt":
            default = Path(os.environ.get("ProgramFiles", "")) / "Tesseract-OCR/tesseract.exe"
            executable = str(default) if default.is_file() else None
        for box in possible:
            if executable:
                verified = reread_label(image, box, expected, executable)
                if verified:
                    hits.append(verified)
    if len(hits) != 1:
        return None
    width, height = size
    xs, ys = zip(*hits[0])
    x0, x1 = max(0, int(min(xs))-3), min(width-1, int(max(xs))+3)
    y0, y1 = max(0, int(min(ys))-3), min(height-1, int(max(ys))+3)
    if not (8 <= x1-x0 <= width*.35 and 7 <= y1-y0 <= height*.09):
        return None
    return x0, y0, x1, y1


def menu_siblings(rows, box, image, references):
    """Require other newly visible entries in the same column, on both sides of this row."""
    x0, y0, x1, y1 = box
    height = y1-y0
    hits = set()
    for polygon, text, confidence in rows:
        if not norm(text) or float(confidence) < .65:
            continue
        xs, ys = zip(*polygon)
        left, right, top, bottom = int(min(xs)), int(max(xs)), int(min(ys)), int(max(ys))
        if (not .35*height <= bottom-top <= 1.8*height or right <= left
                or abs(left-x0) > max(9, height*.7)):
            continue
        dy = (top+bottom-y0-y1)/2
        if not .8*height <= abs(dy) <= 5*height:
            continue
        if transient_label(image, (left, top, right, bottom), references):
            hits.add("above" if dy < 0 else "below")
    return hits == {"above", "below"}


def locate_menu_option(image, references, label, engine):
    """Read the transient panel, then confirm the target and its neighbours against the original frames."""
    try:
        from menu_region_ocr import menu_rows
    except ImportError:
        return None

    expected = norm(label)
    found = {}
    for rows in menu_rows(image, references[-1], label, engine=engine):
        for polygon, text, confidence in rows:
            if norm(text) != expected or float(confidence) < .88:
                continue
            xs, ys = zip(*polygon)
            x0, y0 = max(0, int(min(xs))), max(0, int(min(ys)))
            x1, y1 = min(image.width, int(max(xs))), min(image.height, int(max(ys)))
            box = (x0, y0, x1, y1)
            if (x1-x0 >= 6 and y1-y0 >= 5 and transient_label(image, box, references)
                    and menu_siblings(rows, box, image, references)):
                found[box] = (max(0, x0-3), max(0, y0-3), min(image.width-1, x1+3), min(image.height-1, y1+3))
    return next(iter(found.items())) if len(found) == 1 else None


def draw_marker(image, box, number):
    draw = ImageDraw.Draw(image)
    draw.rectangle(box, outline="black", width=4)
    draw.rectangle(box, outline="#ffcf33", width=2)
    font = ImageFont.load_default()
    x, y = box[:2]
    badge = str(number)
    badge_width = int(draw.textlength(badge, font=font)) + 8
    x = min(x, image.width-badge_width)
    y = y-17 if y >= 17 else min(image.height-16, box[3]+1)
    draw.rectangle((x, y, x+badge_width, y+15), fill="#ffcf33", outline="black")
    draw.text((x+4, y+1), badge, font=font, fill="black")


def annotate(image, box, number, output):
    draw_marker(image, box, number)
    image.save(output, "PNG")


def grab(video, time, dest, *, pts=None):
    # Input seeking with re-encoding uses ffmpeg accurate_seek (decode to timestamp).
    dest.unlink(missing_ok=True)  # FFmpeg can exit 0 without a frame at EOF.
    result = subprocess.run(
        ["ffmpeg", "-v", "info" if pts is not None else "error", "-nostdin", "-ss", f"{time:.6f}", "-i", str(video),
         "-map", "0:v:0", "-frames:v", "1", "-vf", "scale='min(1920,iw)':-2" + (",showinfo" if pts is not None else ""),
         "-y", str(dest)], capture_output=True, timeout=120)
    if result.returncode or not dest.is_file() or not dest.stat().st_size:
        return False
    if pts is not None:
        first = re.search(rb"\bn:\s*0\s+pts:\s*-?\d+\s+pts_time:([\d.eE+-]+)", result.stderr)
        if first is None:
            return False
        pts.append(time + float(first[1]))
    return True


def menu_references(video, begin, end, work):
    """Collect original bookend frames around the spoken menu operation."""
    points, images = [], []
    for t in (begin, end - .08):
        file = work / "menu-reference.png"
        if t < begin:
            return None
        try:
            if not grab(video, t, file, pts=points):
                return None
            with Image.open(file) as frame:
                images.append(frame.convert("RGB"))
        except (OSError, subprocess.TimeoutExpired):
            return None
    return (points, images) if points[0] < points[1] < end else None


def transient_label(image, box, references):
    """The boxed area changed locally and returned, while the surrounding scene stayed put."""
    import numpy as np

    current = image.convert("L")
    def pixels(frame):
        return np.asarray(frame.convert("L"), dtype=np.int16)
    if any(frame.size != current.size for frame in references):
        return False
    scene = pixels(current.resize((96, 54)))
    if any((np.abs(scene - pixels(frame.resize((96, 54)))) > 32).mean() > .20 for frame in references):
        return False
    ref_a, ref_b = (pixels(frame.crop(box)) for frame in references)
    crop = pixels(current.crop(box))
    if (np.abs(ref_a - ref_b) > 20).mean() > .15:
        return False
    for previous in (ref_a, ref_b):
        bands = np.array_split(np.abs(crop - previous), 3, axis=1)
        if not all(band.size and (band > 20).mean() > .25 for band in bands):
            return False
    return True


def magnified_menu_sequence(frames, points, box, number, output):
    """Keep all three original colour crops aligned; mark only the observed menu item."""
    from step_context_frames import clock
    image = frames[1]
    x0, y0, x1, y1 = box
    crop = (max(0, x0-72), max(0, y0-38), min(image.width, x1+72), min(image.height, y1+38))
    w, h = 2*(crop[2]-crop[0]), 2*(crop[3]-crop[1])
    band = 22
    sheet = Image.new("RGB", (w, 3*(h+band)), "#242424")
    for k, (frame, pts) in enumerate(zip(frames, points)):
        y = k*(h+band)
        ImageDraw.Draw(sheet).text((4, y+4), f"{k+1}   {clock(pts)}", fill="white")
        view = frame.convert("RGB").crop(crop).resize((w,h), Image.Resampling.NEAREST)
        sheet.paste(view, (0,y+band))
    offset = h+2*band
    drawn = tuple((n-crop[i%2])*2 + (offset if i%2 else 0) for i,n in enumerate(box))
    draw_marker(sheet, drawn, number)
    sheet.save(output, "PNG")
    return crop, drawn, sheet.size, offset


def ground_note(note: Path, video: Path, srt: Path, evidence: dict | None = None) -> int:
    """Save verified illustrations alongside the note. Leave uncertain steps as text."""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        RapidOCR = None
        print("未安装 RapidOCR；字幕匹配的时段可供复核，正文保留文字步骤。", flush=True)
    from generate_note import STEP_CUE_SECONDS

    windows = read_cue_windows(srt)
    cues = [(t, text) for t, _, text in windows]
    cue_text = dict(cues)
    cue_ends = {start: end for start, end, _ in windows}
    from step_context_frames import collect_review_candidates, claims_consistent
    original = note.read_text(encoding="utf-8")
    lines = clear_auto_blocks(note, original, evidence).splitlines(keepends=True)
    assets = note.parent / "assets" / (note.stem + "-assets")
    engine = None
    used = set()
    inside_fence = False
    with tempfile.TemporaryDirectory(prefix="step-frame-") as temp:
        candidate = Path(temp) / "candidate.png"
        for i, line in enumerate(lines):
            if line.lstrip().startswith(("```", "~~~")):
                inside_fence = not inside_fence
            step = STEP.match(line)
            if inside_fence or not step:
                continue
            nearby = next((s.strip() for s in lines[i+1:i+4] if s.strip()), "")
            if nearby.startswith(("<!-- step-frame -->", "<!-- step-context -->", "![", "> ![")):
                continue
            anchor = CLOCK.search(step[3])
            target = targets(step[3])
            if not anchor or not target or DRAG_ACTION.search(step[3]):
                continue
            label, aliases = target
            anchor_time = seconds(anchor[1])
            times = cue_times(cues, anchor_time, aliases)
            times = [t for t in times if claims_consistent(CLOCK.sub("", step[3]), cue_text[t])]
            if not times:
                continue
            # A spoken cue may run past its 8s bucket boundary. Stop at the first
            # actual cue of the next bucket, and never exceed 8s from the anchor.
            next_bucket = (anchor_time // STEP_CUE_SECONDS + 1) * STEP_CUE_SECONDS
            window_end = min(anchor_time + STEP_CUE_SECONDS,
                             next((ts for ts, _ in cues if ts >= next_bucket), float("inf")))
            menu = bool(MENU_CHOICE.search(step[3]))
            if menu and not re.search(r"(?:选择|选中|点选|点击|单击|切换(?:到|至|为)?)\s*(?:「|“)?`"
                                      + re.escape(label) + r"`", step[3], re.I):
                continue
            references = None
            samples = (times[0]+1, times[-1]+2, times[0]+4, times[0])
            if menu:
                from step_context_frames import temporal_probe_times
                begin = times[0]
                event_end = min(cue_ends[begin], window_end)
                samples = temporal_probe_times(video, begin, event_end)
                # The option can disappear shortly after the speaker names it.
                around_end = min(event_end + 1, window_end)
                references = menu_references(video, begin, around_end, Path(temp)) if samples else None
                if not references:
                    continue
            elif RapidOCR is None:
                continue
            if engine is None and RapidOCR is not None:
                engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
            for t in dict.fromkeys(samples):
                if t >= window_end:
                    continue
                key = (label, round(t, 3) if menu else int(t))
                observed = []
                if key in used or not grab(video, t, candidate, pts=observed if menu else None):
                    continue
                with Image.open(candidate) as image:
                    if menu:
                        if not references[0][0] < observed[0] < references[0][1]:
                            continue
                        match = locate_menu_option(image, references[1], label, engine)
                        if match is None:
                            continue
                        box, draw_box = match
                    else:
                        rows, _ = engine(str(candidate))
                        box = locate(rows or [], label, image.size, image)
                        if box is None:
                            continue
                        from omni_control import refine_control_box
                        draw_box = refine_control_box(image, box, rows or [])
                    filename = f"step-{i+1}-{int(t*1000)}.png"
                    assets.mkdir(parents=True, exist_ok=True)
                    annotate(image.convert("RGB"), draw_box, step[2], assets / filename)
                    if menu:
                        zoom = assets / (Path(filename).stem + "-detail.png")
                        phase_pts = [references[0][0], observed[0], references[0][1]]
                        phase_frames = (references[1][0], image, references[1][1])
                        crop, zoom_box, zoom_size, offset = magnified_menu_sequence(
                            phase_frames, phase_pts, draw_box, step[2], zoom)
                    transition = None
                    if not menu and re.search(r"单击|点击|点按|按下", step[3]):
                        from control_transition import find_transition, save_strip
                        transition = find_transition(video, image, box, anchor_time, window_end)
                indent = step[1] + " " * (len(step[2])+2)
                ref = (assets / filename).relative_to(note.parent).as_posix()
                if evidence is not None:
                    evidence[ref] = {"kind": "control_label", "label": label,
                                     "frame_seek_seconds": t, "matching_cues_seconds": times,
                                     "ocr_box_xyxy": list(box), "drawn_box_xyxy": list(draw_box),
                                     "image_size_px": list(image.size)}
                detail = ""
                if menu:
                    zoom_ref = zoom.relative_to(note.parent).as_posix()
                    if evidence is not None:
                        evidence[ref].update(source_frame_pts_seconds=observed,
                                             comparison_frame_pts_seconds=references[0],
                                             verification_scope="transient_label_visible",
                                             execution_verified=False)
                        evidence[zoom_ref] = {**evidence[ref], "related_control_frame": ref,
                                              "source_frame_pts_seconds": phase_pts, "boxed_panel": 2,
                                              "source_crop_xyxy": list(crop), "source_box_xyxy": list(draw_box),
                                              "source_image_size_px": list(image.size), "drawn_box_xyxy": list(zoom_box),
                                              "ocr_box_xyxy": [(v-crop[k%2])*2 + (offset if k%2 else 0)
                                                               for k,v in enumerate(box)],
                                              "image_size_px": list(zoom_size)}
                    detail = (f"\n{indent}![{label} 同一位置的三张原片局部图](<{zoom_ref}>)\n\n"
                              f"{indent}从上往下依次观察变化前、选项可见时和变化后的同一位置。\n")
                if transition:
                    strip = assets / (Path(filename).stem + "-transition.png")
                    save_strip(transition, strip)
                    strip_ref = strip.relative_to(note.parent).as_posix()
                    if evidence is not None:
                        evidence[strip_ref] = {"kind": "local_transition", "label": label,
                                               "source_frame_pts_seconds": list(transition.times),
                                               "related_control_frame": ref}
                    detail = (f"\n{indent}![{label} 局部灰度对照](<{strip_ref}>)\n\n"
                              f"{indent}上图三帧按原片时间排列：该控件区域先变暗，随后恢复。\n")
                if menu:
                    from step_context_frames import clock as precise_clock
                    caption = f"原片 {precise_clock(observed[0])} · 黄框标出此刻可见的「{label}」。"
                else:
                    clock = f"{int(t)//3600:02}:{int(t)//60%60:02}:{int(t)%60:02}"
                    caption = f"原片 {clock} · 黄框标出「{label}」。"
                lines[i] = (line.rstrip("\n") + "\n\n" + indent + "<!-- step-frame -->\n"
                            + indent + f"![步骤 {step[2]}，界面文字 {label}](<{ref}>)\n\n"
                            + indent + caption + "\n" + detail
                            + indent + "<!-- /step-frame -->\n")
                used.add(key)
                break
    collect_review_candidates(lines, note, video, cues, assets, evidence,
                              cue_ends=cue_ends)
    result = "".join(lines)
    if result != original:
        with tempfile.NamedTemporaryFile(dir=note.parent, suffix=".tmp", delete=False,
                                         mode="w", encoding="utf-8") as tmp:
            tmp.write(result)
        Path(tmp.name).replace(note)
    return len(used)
