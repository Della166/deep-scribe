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

## [2026.11.26]

### Added
- 🔀 Switchable note-generation providers: `NOTES_PROVIDER` = deepseek (default) / kimi / minimax, or any OpenAI-compatible endpoint via `NOTES_MODEL` / `NOTES_API_URL`; active provider key auto-injected into legacy `DEEPSEEK_API_KEY` so existing scripts need zero changes
- 🪜 `--step-frames` mode for operation/tutorial lessons: subtitle-driven step extraction with FFmpeg+Pillow+RapidOCR frame verification, optional OmniParser v3 control-border detection, machine-readable `.steps.json` index beside each note
- 🎙️ Podcast mode: segmented detail-preserving assembly for interview sources (path contains 播客)
- 🔊 `scripts/transcribe_sequential.py`: sequential faster-whisper transcription (parallel CUDA transcriptions hard-crash on some setups)
- 🔧 `scripts/fix_note_asset_links.py`: idempotent broken-image-link repairer (dry-run by default)

### Fixed
- 🩹 Streaming hang: keepalive-only responses never tripped the read timeout — wall-clock cap `NOTES_STREAM_MAX_SEC` (default 900s) hands over to the retry chain; heartbeat moved before the blank-line filter
- 🛡️ Batch pipeline hardening: single-pass pruned `os.walk` (pathological deep trees), rate-limited scan heartbeat (slow-but-alive vs truly hung), yt-dlp unmerged-stream junk filtering, full-stem dedup keys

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
