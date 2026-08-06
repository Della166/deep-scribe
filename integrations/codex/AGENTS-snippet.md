# Codex / OpenAI Codex Integration

Add this snippet to your `~/.codex/AGENTS.md`:

```markdown
# 视频笔记生成（video-notes）
当用户说「把视频/课程做成笔记」「生成视频笔记」「处理视频文件夹」或给视频/文件夹/链接要求deep-scribe时，调：
\`\`\`bash
python "/path/to/video_notes.py" "<输入>" --output "<vault 路径>"
\`\`\`
工具会自动：抽帧（claude-video /watch）→ DeepSeek 生成百度风格图文笔记 → 加 📊 知识小结 + ==高亮== + Obsidian Callout。
```

Replace `/path/to/video_notes.py` with the actual install path on your machine.
