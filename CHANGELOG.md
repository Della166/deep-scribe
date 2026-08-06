# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### TODO
- [ ] PyPI publish (when stable)
- [ ] Test suite
- [ ] Multi-language support (English / Japanese)
- [ ] Plugin for direct Obsidian insertion

## [0.1.0] - 2026-08-06

### Added
- 🎉 Initial release
- ✅ Unified CLI: `python video_notes.py <input>` accepts folder / file / URL
- ✅ Auto-detect input type and route to correct pipeline
- ✅ Frame extraction via claude-video `/watch`
- ✅ DeepSeek V4 Pro for note generation (百度网盘 AI 笔记风格)
- ✅ Auto-append 📊 知识小结 table (knowledge summary)
- ✅ Obsidian enhancement: `==高亮==` + Callout blocks
- ✅ Baidu Qianfan API as optional alternative (better for Chinese content)
- ✅ Cross-platform support (Windows / macOS / Linux)
- ✅ Auto-detect Obsidian vault and claude-video plugin location
- ✅ Claude Code skill integration
- ✅ Codex AGENTS.md integration

### Verified On
- **Course**: AI Evals For Engineers & PMs (Maven, Cohort 2)
- **41 videos** processed end-to-end
- **209 screenshots** embedded
- **~3 RMB total cost** (DeepSeek)
- **~2 hours total time** (including retries)

### Known Issues
- Y: drive (network drive) occasionally disconnects → retry needed
- DeepSeek SSE streams can break under proxy → streaming + retry built in
- Baidu API image URLs expire in 8h → download immediately
