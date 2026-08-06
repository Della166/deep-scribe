#!/usr/bin/env python3
"""
enhance_obsidian.py — 给已有笔记追加 Obsidian 高亮 + Callout。

不重新生成内容，只做精准增强：
- 找 5-10 句关键句子（定义/数字/结论），用 == 包起来
- 把 2-3 段洞察转为 > [!tip] / > [!warning] callout
- 保留所有原有内容
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from generate_note import load_env, call_deepseek  # type: ignore

ROOT = Path("/path/to/deep-scribe/AI-Evals-Course")

# Find all notes to process
def collect_notes() -> list[tuple[str, Path]]:
    notes = []
    # Lessons
    for week in [1, 2, 3, 4]:
        for f in (ROOT / f"Week-0{week}").glob("*.md"):
            if any(s in f.name for s in ["claude-draft", "v4pro-v1", ".raw"]):
                continue
            notes.append((f.stem, f))
    # Workshops
    for f in (ROOT / "Workshops").rglob("*.md"):
        if "_tmp" in str(f):
            continue
        notes.append((f.stem, f))
    return notes


SYSTEM_PROMPT = """你是一位 Obsidian 笔记美化专家。你的任务是给已有的中文技术笔记**精准追加** Obsidian 原生视觉元素，让笔记更适合"无痛通读 + 标重点"。

## 你的工具

### 1. `==高亮==` 语法（Obsidian 渲染成黄色高亮）

**用途**：标记**最关键**的句子或短语，让读者一眼看到重点。

**使用规则**：
- **每份笔记最多 8 处高亮**（稀缺才珍贵）
- 只标记以下类型的内容：
  - 核心定义（一句话讲清概念本质）
  - 关键数字 / 量化结论（如 "击败了 X" "提升了 38%"）
  - 反直觉的洞察（如"分析阶段占 75% 时间"）
  - 决定成败的关键判断（如"必须先关闭理解湾再处理规格湾"）
- **不要标记**：常规解释、过渡句、列举项、废话
- **高亮范围**：只包关键短语，不要包整段

**示例**：
```markdown
原: J1-micro (1.7B) 击败了 GPT-4o-mini 和 Claude 3 Opus，证明关键是推理链结构。
改: J1-micro (1.7B) ==击败了 GPT-4o-mini 和 Claude 3 Opus==，证明关键是推理链结构。
```

### 2. Obsidian Callout 块（渲染成带图标和颜色的卡片）

**用途**：把零散的关键洞察结构化、视觉化。

**类型**：
- `> [!tip] 关键洞察` — 核心建议 / 高价值结论
- `> [!warning] 常见陷阱` — 反模式 / 易错点
- `> [!note] 补充说明` — 重要上下文 / 概念解释
- `> [!quote] 讲师原话` — 值得记住的金句

**使用规则**：
- **每份笔记最多 4 个 Callout**（保持稀缺）
- 只用于：讲师 war story 的教训、反复强调的核心建议、关键决策点
- Callout 内容要**简洁**（2-4 行）
- 不要把已有内容重复进 Callout

**示例**：
```markdown
> [!tip] 关键洞察
> 评分标准的定义占整个挑战的 60-70%。先让领域专家固化标准，比训练模型更重要。
```

## 重要约束

1. **不增不减原意**：只在合适位置加 == 和 Callout，绝不修改原文含义或删除内容
2. **保留所有原有结构**：frontmatter、标题、表格、列表、图片全部保留
3. **保留时间戳**：`[MM:SS]` 必须原样保留
4. **不要在表格单元格内用高亮**（会破坏渲染）
5. **不要在代码块内用高亮**
6. **完整输出整篇笔记**：从 frontmatter 到最后一个字符，不省略任何部分

## 输出要求

直接输出**完整的修改后笔记 markdown**，不要任何前言、解释、"以下是修改后的笔记"之类的话。
"""


def process_one(note_id: str, note_path: Path) -> dict:
    try:
        content = note_path.read_text(encoding="utf-8")

        # Skip if already has highlights (idempotency)
        if content.count("==") >= 10:  # 5 highlights = 10 == markers
            return {"id": note_id, "status": "skipped",
                    "reason": "already has highlights"}

        env = load_env()
        user_prompt = f"""# 任务
对下面这份 Obsidian 笔记做精准增强：
1. 找 5-8 个关键句，用 `==xxx==` 标记核心短语（不是整句）
2. 找 2-4 处洞察，转成 Obsidian Callout 块（`> [!tip]` / `> [!warning]` / `> [!note]` / `> [!quote]`）
3. 保留所有原内容、结构、时间戳、frontmatter

# 原笔记

{content}

# 输出
直接输出完整修改后的笔记 markdown（从 frontmatter 开头到文末），不要任何前后缀解释。"""

        new_content, usage = call_deepseek(
            api_key=env["DEEPSEEK_API_KEY"],
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=0.2,
            max_tokens=32000,
        )

        # Strip code fence if DeepSeek wrapped output
        if new_content.startswith("```markdown"):
            new_content = new_content[len("```markdown"):].lstrip("\n")
        if new_content.endswith("```"):
            new_content = new_content[:-3].rstrip("\n")

        # Safety check: don't overwrite if new content is suspiciously short
        if len(new_content) < len(content) * 0.7:
            return {"id": note_id, "status": "error",
                    "error": f"new content too short: {len(new_content)} vs {len(content)}"}

        # Count enhancements
        highlights = new_content.count("==") // 2
        callouts = new_content.count("[!tip]") + new_content.count("[!warning]") + \
                   new_content.count("[!note]") + new_content.count("[!quote]")

        # Backup original (just in case)
        backup = note_path.with_suffix(".pre-enhance.md")
        if not backup.exists():
            backup.write_text(content, encoding="utf-8")

        note_path.write_text(new_content, encoding="utf-8")

        return {
            "id": note_id, "status": "ok",
            "highlights": highlights, "callouts": callouts,
            "old_chars": len(content), "new_chars": len(new_content),
            "tokens": usage.get("completion_tokens"),
        }
    except Exception as e:
        return {"id": note_id, "status": "error", "error": str(e)[:200]}


def main():
    notes = collect_notes()
    print(f"=== Enhancing {len(notes)} notes with highlights + callouts (4-way parallel) ===\n")

    t0 = time.time()
    results = []

    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {ex.submit(process_one, nid, np): nid for nid, np in notes}
        for fut in as_completed(futures):
            r = fut.result()
            results.append(r)
            if r["status"] == "ok":
                print(f"  ✅ {r['id']}: {r['highlights']} highlights, "
                      f"{r['callouts']} callouts ({r['new_chars']} chars)")
            elif r["status"] == "skipped":
                print(f"  ⏭️ {r['id']}: {r.get('reason')}")
            else:
                print(f"  ❌ {r['id']}: {r.get('error','')[:80]}")

    elapsed = time.time() - t0
    ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    err = sum(1 for r in results if r["status"] == "error")
    print(f"\n=== Done in {round(elapsed/60,1)} min ===")
    print(f"  ✅ {ok} enhanced  ⏭️ {skipped} skipped  ❌ {err} failed")

    total_highlights = sum(r.get("highlights", 0) for r in results if r["status"] == "ok")
    total_callouts = sum(r.get("callouts", 0) for r in results if r["status"] == "ok")
    print(f"  Total: {total_highlights} highlights + {total_callouts} callouts added")

    report = ROOT / "_enhance-report.json"
    report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
