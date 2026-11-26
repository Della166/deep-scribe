# Contributing to Video Notes

Thanks for your interest in improving this tool! 🎬

## 🚀 Quick Start for Contributors

```bash
# 1. Fork & clone
git clone https://github.com/YOUR_USERNAME/video-notes.git
cd video-notes

# 2. Set up environment
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e ".[dev]"

# 3. Set your API key
cp .env.example ~/.config/video-notes/.env
# Edit ~/.config/video-notes/.env with your DeepSeek API key

# 4. Test on a sample video
python video_notes.py "path/to/test.mp4" --output ./test-output
```

## 🛠️ Project Structure

```
video-notes/
├── video_notes.py            ← Main CLI entry point
├── scripts/                  ← Internal modules
│   ├── generate_note.py      ← DeepSeek note generator
│   ├── generate_workshop_note.py ← Workshop-style note gen
│   ├── append_summary.py     ← Add 📊 knowledge summary table
│   ├── enhance_obsidian.py   ← Add ==highlights== + Callouts
│   ├── extract_all_frames.py ← Frame extraction + insertion
│   ├── sync_to_vault.py      ← Sync output to Obsidian vault
│   └── prompts/              ← Prompt templates
│       ├── course_lesson_system.md         ← Lesson style
│       ├── workshop_ui_walkthrough_system.md ← Workshop style
│       └── baidu_style_system.md           ← Baidu style (alt)
├── skills/
│   └── video-notes/SKILL.md  ← Claude Code skill
└── pyproject.toml
```

## 🧪 Testing

```bash
# Run tests (when we have them)
pytest

# Type checking
mypy video_notes.py scripts/

# Linting
ruff check .
```

## 🎨 Prompt Engineering

The quality of notes depends heavily on the prompts in `scripts/prompts/`. If you want to improve output:

1. Edit the relevant prompt file (e.g., `course_lesson_system.md`)
2. Test on a short video (`--skip-frames` for speed):
   ```bash
   python video_notes.py test.mp4 --output ./test --skip-frames
   ```
3. Iterate until quality is good
4. Submit a PR with before/after examples

## 🌍 Internationalization

Currently the tool produces **Chinese** notes by default. To add other languages:

1. Create new prompt files: `course_lesson_system_en.md`, etc.
2. Add `--lang` flag to `video_notes.py`
3. Submit PR

## 📦 Releasing

Maintainers only:

```bash
# Bump version in pyproject.toml
# Update CHANGELOG.md
git tag v0.X.Y
git push --tags
# GitHub Actions will publish to PyPI
```

## 🐛 Reporting Issues

When reporting bugs, please include:

1. **OS**: Windows / macOS / Linux
2. **Python version**: `python --version`
3. **Input type**: file / folder / URL
4. **Error output**: full traceback
5. **Video info**: duration, format, has-subtitles?
6. **Config**: which API key (DeepSeek/Baidu), any env overrides?

## 💬 Discussions

- 💡 Feature ideas → [GitHub Discussions](https://github.com/Della166/deep-scribe/discussions)
- 🐛 Bugs → [Issues](https://github.com/Della166/deep-scribe/issues)
- 🤝 PRs welcome for any size of contribution

## 📜 License

By contributing, you agree your contributions are licensed under MIT.
