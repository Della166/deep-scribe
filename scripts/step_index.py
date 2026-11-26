"""Export Markdown instructions and their traceable evidence as a UTF-8 JSON sidecar."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path, PureWindowsPath


CONFIG = Path.home() / ".config" / "video-notes" / "source-roots.json"
CLOCK = r"(?:\d{1,3}:)?\d{1,3}:\d{2}(?:\.\d{1,3})?"
IMAGE = re.compile(r'^\s*!\[([^\]]*)\]\(<?(.+?\.(?:jpg|jpeg|png|webp|gif))>?\)\s*$', re.I)
WIKI_IMAGE = re.compile(r'^\s*!\[\[([^\]|]+\.(?:jpg|jpeg|png|webp|gif))(?:\|[^\]]*)?\]\]\s*$', re.I)
ITEM = re.compile(r'^\s*(\d+)[.、)]\s*(.+)')
LABELED_ITEM = re.compile(r'^\s*(?:步骤\s*(\d+)|第\s*(\d+)\s*步)[.、）) ：:]*\s*(.+)')
HEADING = re.compile(r'^(#{1,6})\s+(.+)')
LIST_SECTION = re.compile(r"材料清单|所需材料|工具清单|所需工具|素材清单|资源列表|复习题|思考题|选择题|自测题|术语表|参考资料|推荐阅读|\b(?:materials|supplies|quiz|glossary|references)\b", re.I)
NON_PROCEDURAL = re.compile(
    r"材料清单|所需材料|工具清单|所需工具|素材清单|资源列表|课程目标|学习目标|复习题|自测|"
    r"思考题|选择题|问答|术语表|分析维度|知识小结|内容预告|考察什么|为什么|节点定义|"
    r"参考资料|推荐阅读|^\W*(?:材料|素材|工具|资源|原理|定义|原因|规则|金句)\W*$|"
    r"\b(?:materials|supplies|quiz|questions|glossary|references)\b", re.I)
PROCEDURAL = re.compile(r"步骤|实操$|示范$|操作$|演示$|流程$|做法$|顺序$|方法$|如何检查|检查与修复|procedure|instructions", re.I)
ACTION = re.compile(
    r"点击|单击|双击|按住|按下|按\s*`|选择|选中|选取|输入|查找|找到|建立|新建|创建|"
    r"切换|添加|删除|调整|连接|拖动|拖入|执行|进入|退出|打开|展开|使用|确认|检查|"
    r"查看|观察|修改|设置|导出|导入|保存|准备|安装|运行|绘制|复制|粘贴|裁剪|移动|"
    r"对齐|启用|禁用|隐藏|搜索|尝试|拧紧|松开|加入|倒入|搅拌|混合|加热|称取|切成|"
    r"测量|折叠|折起|剪下|放入|取出|穿过|捏紧|对折|等待|依次|切回|拉出|画出|套入|拧开|拧上|选\s|"
    r"\b(?:open|click|press|select|check|add|mix|fold|cut|measure|install|run)\b", re.I)


def _procedural(section, body, labeled, followed_by_evidence):
    if (any(LIST_SECTION.search(h) for h in section)
            or (section and NON_PROCEDURAL.search(section[-1])) or body.rstrip().endswith(("？", "?"))):
        return False
    if labeled or followed_by_evidence or "原片时间待核对" in body or any(PROCEDURAL.search(h) for h in section[-1:]):
        return True
    # Outside a named procedure require an actual instruction near the beginning.
    opening = re.sub(r'^\s*\[' + CLOCK + r'\]\s*', '', body).lstrip("* ")
    return bool(ACTION.search(opening[:32]))


def _clock_ms(seconds):
    ms = round(seconds * 1000)
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02}.{ms%1000:03}"


def _image_digest(path):
    try:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def resolve_video_source(video: Path | None, *, config: Path = CONFIG,
                         allow_environment: bool = True) -> dict:
    """Prefer an explicitly supplied original or a validated cache-root mapping."""
    def compatible(candidate):
        try:
            return candidate.is_file() and (video is None or not video.is_file()
                    or candidate.stat().st_size == video.stat().st_size)
        except OSError:
            return False

    explicit = os.environ.get("VIDEO_NOTES_SOURCE_VIDEO") if allow_environment else None
    if explicit and compatible(Path(explicit)):
        return {"path": Path(explicit).as_posix(), "basis": "explicit_original", "available": True}
    try:
        mappings = json.loads(config.read_text(encoding="utf-8-sig")).get("mappings", [])
    except (OSError, ValueError, AttributeError):
        mappings = []
    if not isinstance(mappings, list):
        mappings = []
    matched_cache = False
    for item in mappings:
        if not video or not isinstance(item, dict):
            continue
        try:
            cached = Path(item["cache_root"])
            source = Path(item["source_root"])
            if not cached.is_absolute() or not source.is_absolute():
                continue
            candidate = source / video.absolute().relative_to(cached)
        except (KeyError, TypeError, ValueError, OSError):
            continue
        matched_cache = True
        if compatible(candidate):
            return {"path": candidate.as_posix(), "basis": "mapped_original", "available": True}
    if video is None:
        return {"path": None, "basis": "unknown", "available": False}
    try:
        available = video.is_file()
    except OSError:
        available = False
    return {"path": video.as_posix(), "basis": "cache_fallback" if matched_cache else "supplied_path",
            "available": available}


def _times(text):
    return list(dict.fromkeys(re.findall(r'(?<![\d:])(' + CLOCK + r')(?![\d:])', text)))


def _field(text, key):
    if not text.startswith("---\n"):
        return None
    front = text.partition("\n---\n")[0]
    value = re.search(r"^" + key + r":\s*(.+?)\s*$", front, re.M)
    if not value:
        return None
    raw = value[1]
    if raw.startswith('"'):
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return raw.strip("'\"")


def build_step_index(note: Path, text: str, source: dict, verified=None, *, _before_review_partition=False):
    """Index literal instructions; attach an image to a step only via explicit evidence."""
    verified = verified or {}
    steps, figures, path, other_items = [], [], [], []
    hashes = {}
    lines = text.splitlines()
    front = bool(lines and lines[0] == "---")
    fence = None
    last_step = None
    in_frame = False
    for index, line in enumerate(lines):
        number = index + 1
        if front:
            if index and line == "---":
                front = False
            continue
        delimiter = re.match(r'^\s*(`{3,}|~{3,})', line)
        if delimiter:
            marker = delimiter[1]
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            continue
        if fence:
            continue
        stripped = line.strip().removeprefix(">").lstrip()
        if stripped in {"<!-- step-frame -->", "<!-- step-context -->"}:
            in_frame = "source_context" if "step-context" in stripped else "step_frame"
            continue
        if stripped in {"<!-- /step-frame -->", "<!-- /step-context -->"}:
            in_frame = False
            last_step = None
            continue
        head = HEADING.match(line)
        if head:
            depth = len(head[1])
            path = [part for part in path if part[0] < depth] + [(depth, head[2])]
            last_step = None
        section = [name for _, name in path]
        enumerated = ITEM.match(line)
        labeled = LABELED_ITEM.match(head[2] if head else line)
        if enumerated or labeled:
            order = int(enumerated[1] if enumerated else labeled[1] or labeled[2])
            body = enumerated[2] if enumerated else labeled[3]
            if not body.strip():
                continue
            following = next((value.strip() for value in lines[index+1:index+4] if value.strip()), "")
            if not _procedural(section, body, labeled, following in {"<!-- step-frame -->", "<!-- step-context -->"}):
                other_items.append({"line": number, "section": section, "number": order, "text": body})
                last_step = None
                continue
            spoken = "口述示例" in body or any("口述示例" in h for h in section)
            last_step = {"id": f"L{number}", "line": number, "section": section, "number": order,
                         "kind": "numbered_instruction" if enumerated else "labeled_instruction",
                         "text": body, "note_timestamps": _times(body), "figure_ids": [],
                         "missing_details_marked": bool(re.search("未说明|待核[验对]|未确认", body)),
                         "basis": "spoken_example" if spoken else "note_text_only",
                         "execution_verified": False}
            steps.append(last_step)
            continue
        image, wiki = IMAGE.match(stripped), WIKI_IMAGE.match(stripped)
        if image or wiki:
            relative = image[2] if image else wiki[1]
            target = Path(relative)
            if target.is_absolute() or ".." in target.parts or "://" in relative:
                continue
            fig_id = f"F{len(figures)+1}"
            quoted = (s.strip().removeprefix(">").strip() for s in lines[index+1:index+4])
            next_line = next((s for s in quoted if s), "")
            caption = next_line.strip("*") if (next_line.startswith("*") or next_line.startswith("原片 ")) else None
            record = dict(verified.get((relative, number), verified.get(relative, {})))
            if in_frame == "source_context" and record.get("kind") != "human_reviewed_frame":
                record["kind"] = "source_context"
            if record.get("kind") == "source_context":
                record["verification_scope"] = ("reviewed_observation_only" if record.get("reviewed_observation")
                                                else "spoken_interval_only")
                record["execution_verified"] = False
                pts = record.get("frame_pts_seconds")
                if isinstance(pts, list) and all(isinstance(t, (int, float)) and t >= 0 for t in pts):
                    record["frame_pts_hhmmss_milliseconds"] = [_clock_ms(t) for t in pts]
            manual_steps = record.pop("step_lines", ())
            # Some hand-edited guides keep the numbered instructions in the
            # figure caption itself. Preserve those explicit associations.
            if caption:
                for ordinal, instruction in re.findall(
                    r"步骤\s*(\d+)\s*[：:]?\s*(.+?)(?=步骤\s*\d+|$)", caption
                ):
                    steps.append({"id": f"F{len(figures)+1}.{ordinal}", "line": number,
                                  "section": section, "number": int(ordinal),
                                  "kind": "caption_instruction", "text": instruction.strip(),
                                  "note_timestamps": _times(caption), "figure_ids": [fig_id],
                                  "missing_details_marked": False,
                                  "basis": ("visual_evidence_attached" if record.get("kind") == "human_reviewed_frame"
                                            else "caption_text"), "execution_verified": False})
            links = [s for s in steps if s["line"] in manual_steps]
            if in_frame and last_step:
                links.append(last_step)
            for step in links:
                if fig_id not in step["figure_ids"]:
                    step["figure_ids"].append(fig_id)
                if record.get("kind") in {"control_label", "local_transition", "human_reviewed_frame"}:
                    step["basis"] = "visual_evidence_attached"
                elif record.get("kind") == "source_context" and record.get("reviewed_observation"):
                    step["basis"] = "visual_evidence_attached"
            if relative not in hashes:
                hashes[relative] = _image_digest(note.parent/target)
            figures.append({"id": fig_id, "line": number, "section": section, "file": relative,
                            "exists": (note.parent/target).is_file(), "image_sha256": hashes[relative],
                            "alt": image[1] if image else None,
                            "caption": caption, "caption_timestamps": _times(caption or ""),
                            "evidence": record or {"kind": "existing_illustration_unverified"}})
        elif stripped and not in_frame and not head:
            last_step = None
    payload = {"schema_version": 4, "note": note.name, "title": _field(text, "title"),
            "markdown_sha256_lf_utf8": hashlib.sha256(text.replace("\r\n","\n").encode("utf8")).hexdigest(),
            "source_video": source,
            "evidence_scope": "review_candidates 中的图片只与口述时段有关，画面内容仍待核对。frame_pts_seconds 为各格原片显示时间。控件可见、局部明暗变化及人工记录只证明各自列明的画面状态。操作执行需独立证据。",
            "steps": steps, "other_numbered_items": other_items, "figures": figures}
    if not _before_review_partition:
        _separate_candidates(note, payload, lines, verified.get("__review_candidates__", []))
    return payload


def _separate_candidates(note, payload, lines, incoming):
    """Keep speech-only contact sheets out of the published figure collection."""
    steps, figures = payload["steps"], payload["figures"]
    candidates = list(incoming)
    for figure in list(figures):
        record = figure["evidence"]
        if record.get("kind") != "source_context" or record.get("reviewed_observation"):
            continue
        figures.remove(figure)
        linked = [s for s in steps if figure["id"] in s["figure_ids"]]
        for step in linked:
            step["figure_ids"].remove(figure["id"])
        for step in linked or [None]:
            candidates.append({**record, "file": figure["file"], "origin": "legacy_embedded_context",
                               "step_text": lines[step["line"]-1].strip() if step else None,
                               "step_number": step["number"] if step else None, "section": figure["section"],
                               "reason": "旧笔记按口述时段嵌图，具体画面待核对。"})
    result, seen, hashes = [], set(), {}
    for item in candidates:
        relative = item.get("file", "")
        path = PureWindowsPath(relative)
        if not relative or path.drive or path.root or ".." in path.parts or "://" in relative:
            continue
        raw = (item.get("step_text") or "").strip()
        numbered = ITEM.match(raw)
        order = item.get("step_number")
        body = (numbered[2] if numbered else raw).strip()
        matches = [s for s in steps if s["kind"] != "caption_instruction" and s["text"] == body
                   and s["number"] == order and (not numbered or int(numbered[1]) == order)]
        if item.get("section"):
            specific = [s for s in matches if s["section"] == item["section"]]
            matches = specific or matches
        if len(matches) > 1 and item.get("step_line"):
            same_line = [s for s in matches if s["line"] == item["step_line"]]
            matches = same_line or matches
        step = matches[0] if len(matches) == 1 else None
        key = (path.as_posix(), raw, tuple((step or item).get("section") or []),
               step["id"] if step else item.get("id") or item.get("step_line"))
        if key in seen:
            continue
        seen.add(key)
        if relative not in hashes:
            hashes[relative] = _image_digest(note.parent / relative)
        if item.get("image_sha256") and item["image_sha256"] != hashes[relative]:
            raise ValueError(f"候选配图已改变，已保留旧索引：{relative}")
        pts = item.get("frame_pts_seconds") or []
        cues = item.get("subtitle_cues") or []
        candidate = {"id": f"R{len(result)+1}", "kind": "review_candidate", "step_id": step["id"] if step else None,
                     "step_text": raw or None, "step_number": order, "section": (step or item).get("section", []),
                     "step_line": step["line"] if step else None,
                     "link_status": "exact_step" if step else "unmatched_or_ambiguous_step",
                     "anchor_seconds": item.get("anchor_seconds"), "subtitle_cues": cues,
                     "subtitle_record": "provided" if cues else "unavailable",
                     "window_seconds": item.get("window_seconds"),
                     "file": path.as_posix(), "exists": hashes[relative] is not None,
                     "image_sha256": hashes[relative], "frame_pts_seconds": pts,
                     "frame_pts_hhmmss_milliseconds": [_clock_ms(t) for t in pts],
                     "verification_scope": "spoken_interval_only", "visual_match_verified": False,
                     "execution_verified": False, "reason": item.get("reason"), "origin": item.get("origin","subtitle_match")}
        result.append(candidate)
    payload["review_candidates"] = result


def _restore_evidence(previous, current, same_text):
    """Carry reviewed evidence across safe edits without attaching it to different steps."""
    evidence = {}
    for old in previous.get("figures", []):
        record = dict(old.get("evidence", {}))
        if record.get("kind") in {None, "existing_illustration_unverified"}:
            continue
        if (record.get("kind") == "source_context" and not record.get("frame_pts_seconds")
                and not record.get("reviewed_observation")):
            continue
        figures = [f for f in current["figures"] if f["file"] == old["file"] and f["caption"] == old["caption"]]
        def preserve_error():
            return ValueError(f"无法安全迁移已核验配图 {old['file']}。已保留旧索引，请复核变化并提供新的逐图证据。")
        if same_text:
            figures = [f for f in figures if f["line"] == old["line"]]
        if not figures or (not same_text and (not old.get("image_sha256") or
                previous.get("source_video", {}).get("path") != current["source_video"].get("path"))):
            raise preserve_error()
        if old.get("image_sha256") and old["image_sha256"] != figures[0]["image_sha256"]:
            raise preserve_error()
        linked = [s for s in previous.get("steps", []) if old["id"] in s.get("figure_ids", [])
                  and s.get("kind") != "caption_instruction"]
        lines = []
        for step in linked:
            if same_text:
                lines.append(step["line"])
                continue
            matches = [s for s in current["steps"] if s["text"] == step["text"]
                       and s["kind"] != "caption_instruction"]
            local = [s for s in matches if s["section"] == step["section"]]
            matches = local or matches
            if len(matches) != 1:
                raise preserve_error()
            lines.append(matches[0]["line"])
        if not same_text and record.get("kind") in {"source_context", "control_label", "local_transition"}:
            figures = [f for f in figures if sorted(lines) == sorted(
                s["line"] for s in current["steps"] if f["id"] in s["figure_ids"] and s["kind"] != "caption_instruction")]
        if len(figures) != 1:
            raise preserve_error()
        record["step_lines"] = lines
        evidence[(old["file"], figures[0]["line"])] = record
    return evidence


def write_step_index(note: Path, *, markdown: str | None = None, source: dict | None = None,
                     verified: dict | None = None) -> Path:
    text = markdown if markdown is not None else note.read_text(encoding="utf-8-sig")
    if source is None:
        declared = _field(text, "video")
        source = resolve_video_source(Path(declared) if declared else None, allow_environment=False)
        if declared and source["basis"] == "supplied_path":
            source["basis"] = "note_frontmatter"
    output = note.with_suffix(".steps.json")
    # An explicit reindex of an unchanged note must preserve the run's measured
    # OCR coordinates and manual review records, which Markdown alone cannot infer.
    if verified is None and output.is_file():
        try:
            previous = json.loads(output.read_text(encoding="utf8"))
        except (ValueError, OSError) as error:
            raise ValueError(f"无法读取现有步骤索引，已保留原文件：{output}") from error
        comparison = build_step_index(note, text, source, _before_review_partition=True)
        same_text = previous.get("markdown_sha256_lf_utf8") == comparison["markdown_sha256_lf_utf8"]
        evidence = _restore_evidence(previous, comparison, same_text)
        if previous.get("review_candidates"):
            if previous.get("source_video", {}).get("path") != source.get("path"):
                raise ValueError("候选配图原片路径已改变，已保留旧索引。")
            evidence["__review_candidates__"] = [
                item if same_text else {**item, "step_line": None}
                for item in previous["review_candidates"]]
        payload = build_step_index(note, text, source, evidence)
        if payload == previous:
            return output
    else:
        payload = build_step_index(note, text, source, verified)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=note.parent,
                                     suffix=".tmp", delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(payload,stream,ensure_ascii=False,indent=2)
            stream.write("\n")
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(output)
    finally:
        tmp.unlink(missing_ok=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="导出已完成的笔记步骤及配图索引")
    parser.add_argument("note", type=Path)
    args = parser.parse_args()
    print(write_step_index(args.note))
