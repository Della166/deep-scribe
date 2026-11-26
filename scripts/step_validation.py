"""Check timestamps in numbered lesson instructions before publishing a note."""

import re


ANCHOR = re.compile(r"\[(\d{1,3}:\d{2}(?::\d{2})?)\]")
NUMBERED = re.compile(r"^\s*(?:\d+[.、)]|步骤\s*\d+[：:、. ]|第\s*\d+\s*步[：:、. ])\s*(.+)")


def _check(markdown: str, grouped_subtitles: str, *, repair: bool) -> str:
    valid = {m[1] for line in grouped_subtitles.splitlines() if (m := ANCHOR.match(line))}
    found = False
    fenced = None
    lines = markdown.splitlines(keepends=True)
    for i, line in enumerate(lines):
        delimiter = re.match(r"^\s*(`{3,}|~{3,})", line)
        if delimiter:
            if fenced is None:
                fenced = delimiter[1]
            elif delimiter[1][0] == fenced[0] and len(delimiter[1]) >= len(fenced):
                fenced = None
            continue
        item = None if fenced else NUMBERED.match(line)
        if not item:
            continue
        times = ANCHOR.findall(item[1])
        wrong = next((t for t in times if t not in valid), None)
        if wrong is not None:
            if not repair:
                raise ValueError(f"步骤时间 [{wrong}] 未出现在原字幕分组")
            # If a step cites conflicting anchors, leave the complete instruction
            # visible and prevent either frame extractor from attributing it a scene.
            lines[i] = ANCHOR.sub("", ANCHOR.sub("【原片时间待核对】", line, count=1))
            continue
        if times and re.search(r"[\u3400-\u9fffA-Za-z]", ANCHOR.sub("", item[1])):
            found = True
    if not found:
        raise ValueError("未找到含原字幕时间和操作文字的编号步骤")
    return "".join(lines)


def validate_step_markdown(markdown: str, grouped_subtitles: str) -> None:
    """Reject invented source anchors and empty procedural drafts. Allow narrative lists."""
    _check(markdown, grouped_subtitles, repair=False)


def repair_step_anchors(markdown: str, grouped_subtitles: str) -> str:
    """Preserve valid steps and mark steps whose source time cannot be supported."""
    return _check(markdown, grouped_subtitles, repair=True)
