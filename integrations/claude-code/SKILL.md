---
name: video-notes
description: 把视频课/视频文件夹/视频链接一键变成 Obsidian 图文笔记（含截图、知识小结、高亮）。触发条件：用户说"做笔记""deep-scribe""处理视频""视频转笔记""video notes"，或给出视频文件/文件夹/链接要求deep-scribe时调用。
---

# 🎬 Video Notes Skill

把视频自动转化为详细的 Obsidian 图文学习笔记，包含：
- 完整中文笔记（基于字幕 + PPT）
- 视频关键帧嵌入
- 📊 知识小结表（百度风格）
- `==高亮==` + Obsidian Callout

## 触发条件

满足任一即调用本 skill：
- 用户说「帮我把这个视频/课程做成笔记」「生成视频笔记」「处理这个文件夹的视频」
- 用户给视频文件路径（`.mp4` / `.mov` / `.mkv`）并要求"笔记"
- 用户给视频文件夹路径并要求"笔记"
- 用户给视频链接（YouTube/B站/抖音）并要求"笔记"
- 用户输入 `/video-notes` 或 `/vn`

## 调用方式

执行以下命令（**不要修改路径**，这是固定的工具位置）：

```bash
python "/path/to/deep-scribe/video_notes.py" "<用户给的输入>" --output "<vault 输出路径>"
```

### 参数说明

- `<用户给的输入>`：视频文件 / 文件夹 / URL（必填）
- `--output`：输出到 vault 的哪个文件夹（默认 `E:/obsidian/your-vault/Video-Notes`）
- `--skip-frames`：跳过截图（更快，纯文字版）
- `--skip-enhance`：跳过高亮增强
- `--skip-summary`：跳过知识小结（一般不用）

## 行为准则

1. **先确认输出路径**：用户没指定时，根据视频名/课程名推断一个合理的 vault 子目录（如 `E:/obsidian/your-vault/<课程名>`），并问用户是否 OK
2. **预估时间**：每个视频约 2-5 分钟（取决于长度），告诉用户预计总耗时
3. **后台跑**：用 `run_in_background: true` 启动，避免阻塞对话
4. **跑完同步**：完成后告诉用户文件位置（完整绝对路径）
5. **失败重试**：网络断连/Y: 盘断开等错误，自动重试一次

## 推断输出路径的规则

用户给的输入 → 推断的 vault 路径：
- `Y:/your-course-folder/Maven AI Evals/` → `E:/obsidian/your-vault/AI-Evals-Course`
- `D:/课程/React 教程/` → `E:/obsidian/your-vault/React-教程`
- 单视频 `D:/lesson.mp4` → `E:/obsidian/your-vault/Video-Notes`

## 处理流程（脚本自动）

```
1. 识别输入类型（folder / file / URL）
2. 扫描找 .mp4 + .srt + .pptx
3. 每个视频跑：
   a. claude-video /watch 抽 25 帧
   b. DeepSeek V4 Pro 生成百度风格笔记
   c. 自动追加 📊 知识小结表
   d. 加 ==高亮== + Obsidian Callout
4. 输出 .md + assets/ 到指定目录
```

## 工具位置（固定）

- **统一入口**：`/path/to/deep-scribe/video_notes.py`
- **Prompt 模板**：`/path/to/deep-scribe/scripts/prompts/`
- **配置**：`~/.config/video-notes/.env`（DeepSeek key）
- **claude-video 插件**：`C:/Users/YOUR_USERNAME/.claude/plugins/cache/claude-video/`

## 示例对话

**用户**：「帮我处理 `Y:/your-new-course/`」
**你**：跑
```bash
python "/path/to/deep-scribe/video_notes.py" "Y:/your-new-course/" --output "E:/obsidian/your-vault/新课程"
```
**你**：完成后告诉用户：
> ✅ 处理完成，X 份笔记已生成
> 📁 位置：`E:/obsidian/your-vault/新课程/`
> 打开 Obsidian 即可查看。

## 关联

- 工具源码：`/path/to/deep-scribe/`
- 完整文档：`/path/to/deep-scribe/README.md`
- 验证案例：`E:/obsidian/your-vault/AI-Evals-Course/`（41 份成品）
