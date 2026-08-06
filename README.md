# 🎬 视频笔记生成工具 (Video Notes Pipeline)

把任意视频课一键变成 Obsidian 图文笔记，包含：
- ✅ 完整中文笔记（基于字幕 + PPT）
- ✅ 视频关键帧嵌入（claude-video `/watch`）
- ✅ 📊 知识小结表（百度网盘 AI 笔记同款）
- ✅ `==高亮==` + Obsidian Callout（无痛通读工作流）
- ✅ 关键金句 + 术语对照表

## 🚀 快速开始

```bash
# 处理整个课程文件夹
python video_notes.py "Y:/courses/your-course"

# 处理单个视频
python video_notes.py "D:/lesson.mp4"

# 指定输出到 Obsidian vault
python video_notes.py "D:/course" --output "E:/obsidian/your-vault/My-Course"

# 跳过截图（更快，纯文字版）
python video_notes.py "D:/course" --skip-frames

# 跳过截图 + 高亮（最快）
python video_notes.py "D:/course" --skip-frames --skip-enhance
```

## 📋 前置依赖

### 1. API Key

**DeepSeek V4 Pro**（主生成引擎）：
- 注册：https://platform.deepseek.com
- 拿 API Key
- 保存到：`~/.config/video-notes/.env`
  ```
  DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxx
  DEEPSEEK_BASE_URL=https://api.deepseek.com
  ```

### 2. 工具

```bash
# 必装
pip install bce-python-sdk python-pptx requests

# ffmpeg + yt-dlp（用于视频处理）
# Windows:
winget install ffmpeg
winget install yt-dlp

# claude-video 插件（截图提取）
# 在 Claude Code 里安装：
/plugin marketplace add bradautomates/claude-video
/plugin install watch@claude-video
```

### 3. 可选：百度千帆 API（方法 2，对比/补充用）

百度千帆提供**原版百度网盘图文笔记**（含思维导图、自动知识表），但 OCR 在英文技术词上有错误。

- PAT Token：https://console.bce.baidu.com/qianfan/ais/console/PersonalAccessToken/PersonalAccessTokenList
- BOS AK/SK（用于上传本地视频换公网 URL）：https://console.bce.baidu.com/iam/#/iam/accesslist
- 保存到：`~/.config/video-notes/.env.qianfan` 和 `~/.config/video-notes/.env.bos`

## 🏗️ 架构

```
video_notes.py (统一入口)
       │
       ├── detect_input_type()    # 自动识别：folder / file / URL
       │
       ├── [Phase 1] extract_frames()  # claude-video /watch 抽 25 帧
       │
       ├── [Phase 2] generate_note()   # DeepSeek V4 Pro deep-scribe
       │       │
       │       ├── 用 parse_srt()      # 解析字幕
       │       ├── 用 parse_ppt()      # 解析 PPT
       │       └── 用 baidu_style prompt 模板
       │
       ├── [Phase 3] enhance_note()    # 追加 ==高亮== + Callout
       │
       └── [Phase 4] 自动追加 📊 知识小结表
```

## 📁 项目结构

```
/path/to/deep-scribe/
├── video_notes.py                 ← 统一入口（用户调用）
├── README.md                      ← 本文档
│
├── scripts/                       ← 内部脚本
│   ├── generate_note.py           ← 单文件生成器（基础）
│   ├── generate_workshop_note.py  ← Workshop 图文版生成器
│   ├── batch_generate_lessons.py  ← 批量主课
│   ├── batch_generate_workshops.py← 批量 workshop
│   ├── batch_generate_remaining.py← 批量客座+OH
│   ├── append_summary.py          ← 追加知识小结
│   ├── enhance_obsidian.py        ← 批量高亮增强
│   ├── extract_all_frames.py      ← 批量截图提取
│   └── sync_to_vault.py           ← 同步到 Obsidian
│
├── prompts/                       ← Prompt 模板
│   ├── course_lesson_system.md    ← 主课/讲座风格
│   ├── workshop_ui_walkthrough_system.md ← Workshop 操作风格
│   └── baidu_style_system.md      ← 百度风格（备用）
│
└── AI-Evals-Course/               ← 示例输出（本次课程）
    ├── Week-01/ ~ Week-04/
    ├── Workshops/
    └── README.md                  ← 课程总目录
```

## 🎯 使用场景

### 场景 1：处理新课程（文件夹）

```bash
python video_notes.py "Y:/your-new-course/" --output "E:/obsidian/your-vault/新课程"
```

工具会自动：
1. 扫描文件夹找所有 `.mp4`
2. 为每个视频找配套 `.srt`（同目录或 `英文字幕/` 子目录）
3. 找配套 `.pptx`（如有）
4. 跑完整管线
5. 输出 markdown 笔记到指定目录

### 场景 2：处理单个视频

```bash
python video_notes.py "D:/lesson.mp4" --output "E:/obsidian/your-vault/Single"
```

### 场景 3：处理 YouTube 链接

```bash
# 用 claude-video 的 /watch（在 Claude Code 里）
/watch https://youtu.be/xxx
```

URL 处理需要走 Claude Code 内的 `/watch` 命令（自动下载 + 抽帧 + 字幕）。

### 场景 4：批量处理已有课程

```bash
python video_notes.py "Y:/your-course-folder/" --output "E:/obsidian/your-vault/批量"
```

## ⚙️ 高级配置

### 切换 Prompt 风格

编辑 `scripts/prompts/course_lesson_system.md`：
- 改章节编号风格（`1️⃣` vs `一、`）
- 调整密度要求（行数目标）
- 加/减特定章节（如思维导图）

### 调整温度/max_tokens

`scripts/generate_note.py` 里的 `call_deepseek()` 参数：
- `temperature=0.5` (默认，平衡；0.3 = 保守；0.7 = 创意)
- `max_tokens=64000` (够用任何长视频)

### 用百度 API 替代（中文视频推荐）

参考 `_ab-test/baidu-2min-clip/` 里的样品。
百度更适合**中文播客/访谈**，DeepSeek 更适合**英文技术课**。

## 📊 示例案例

### 单个视频（典型用法）

```bash
python video_notes.py "D:/my-lecture.mp4" --output "./output"
```

**预期产出**（50 分钟视频）：

| 项 | 数据 |
|----|------|
| 笔记 markdown | 300-500 行 |
| 嵌入截图 | 20-25 张 |
| 黄色高亮 (`==xxx==`) | 5-8 处 |
| Obsidian Callout | 2-4 个 |
| 📊 知识小结表 | 5-10 行 |
| DeepSeek API 成本 | ~¥0.1 |
| 总耗时 | 3-5 分钟 |

### 整个课程文件夹

```bash
python video_notes.py "D:/my-course/" --output "./course-notes"
```

工具会自动遍历所有视频，每个产出独立的笔记文件。

### 适合的视频类型

| 类型 | 效果 | 备注 |
|------|------|------|
| 在线课程（带字幕） | ⭐⭐⭐⭐⭐ | 最佳，字幕直接用 |
| YouTube 视频 | ⭐⭐⭐⭐⭐ | `/watch` 自动拉字幕 |
| 访谈 / 播客 | ⭐⭐⭐⭐ | Whisper 兜底转写 |
| 录屏教程 | ⭐⭐⭐⭐ | UI 操作能截到关键帧 |
| 纯画面无说话 | ⭐⭐ | Whisper 无能为力，仅靠抽帧 |

## 🐛 常见问题

**Q: 抽帧失败 / "video not found"**
A: Y: 盘（网络盘）偶尔断开。重跑脚本即可（脚本会自动跳过已完成的）。

**Q: DeepSeek 调用超时 / connection reset**
A: 国内代理 + SSE 流不兼容。重试或减小并发（修改 `ThreadPoolExecutor(max_workers=2)`）。

**Q: 笔记质量不好 / 漏点**
A: 编辑 `prompts/course_lesson_system.md` 加强要求，然后重跑。

**Q: 中文视频效果如何？**
A: DeepSeek 中文不错，但百度千帆 API 在原生中文上更流畅。中文场景建议用百度 API（参考 `_ab-test/`）。

**Q: 想加思维导图？**
A: 在 prompt 里要求生成 `markmap` 代码块，Obsidian Mind Map 插件自动渲染。

## 📝 维护

- 工具作者：CK (本机)
- 创建时间：2026-08-06
- 最近更新：2026-08-06
- 验证案例：AI Evals Maven 课程（41 视频）
