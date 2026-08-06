# Example Output

This directory shows what the tool produces. Real example is too large to commit, but here's the structure.

## 📁 Output Layout

After running:
```bash
python video_notes.py "Y:/My-Course/" --output "E:/obsidian/dicaijuandacong/My-Course"
```

You get:
```
My-Course/
├── Lesson-01-Introduction.md          ← Main note (300-500 lines)
├── Lesson-01-Introduction-assets/     ← Screenshots for L1
│   ├── frame_0001.jpg
│   ├── frame_0005.jpg
│   └── ... (20-25 per video)
├── Lesson-02-Deep-Dive.md
├── Lesson-02-Deep-Dive-assets/
│   └── ...
└── _video-notes-report.json           ← Processing stats
```

## 📝 Sample Note Structure

Each generated `.md` note contains:

```markdown
---
title: "Lesson 1: Introduction to X"
course: "Course Name"
presenter: "Instructor Name"
video: "path/to/source.mp4"
duration: "45 min"
tags: ["topic1", "topic2"]
created: 2026-08-06
source_lang: en
note_lang: zh-CN
---

# Lesson 1: 标题

> **一句话总结**：2-3 句话浓缩本节核心洞察。

---

## 📌 核心收获（TL;DR）
- 5-8 条 bullet，每条一个完整洞察

---

## 🎯 学习目标
- ✅ 目标 1
- ✅ 目标 2

---

## 1️⃣ 主章节 1 [MM:SS]

![关键画面描述](assets/frame_0001.jpg)

- **关键点 1**：==高亮的关键短语==
- **关键点 2**：详细内容
    - **子点**：进一步展开

> [!tip] 核心洞察
> 这是一个值得记住的关键点。

---

## 📊 知识小结

| 知识点 | 核心内容 | 重点/易混淆点 | 难度系数 |
|--------|----------|--------------|----------|
| 概念 1 | 一句话定义 | 易错处 | ★★★☆☆ |
| 概念 2 | 一句话定义 | 易错处 | ★★★★☆ |

---

## 💬 关键金句
| ⏱ | 💬 |
|---|---|
| [MM:SS] | "原话引用" |

---

## 📚 关键术语对照
| 中文 | 英文 | 含义 |
|------|------|------|
| 评估 | Evaluation | 系统性测量 |
```

## 📊 Verified Statistics (AI Evals Course)

Real run stats from the verified case:

| Metric | Value |
|--------|-------|
| Total videos | 41 |
| Total notes generated | 41 |
| Avg lines per note | 350 |
| Avg chars per note | 15,000 |
| Total embedded screenshots | 209 |
| Total `==highlights==` | 191 |
| Total Obsidian Callouts | 94 |
| Total cost (DeepSeek) | ¥3 (~$0.40) |
| Total time (including retries) | ~2 hours |
| Output size | 4.5 MB |

## 🔗 See Real Output

The verified case lives at: `E:/obsidian/dicaijuandacong/AI-Evals-Course/` (private)

To reproduce: clone this repo, set up DeepSeek key, find a course video folder, run the tool.
