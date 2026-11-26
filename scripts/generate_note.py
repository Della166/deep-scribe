#!/usr/bin/env python3
"""
generate_note.py — 把视频课转化为详细中文笔记（默认 DeepSeek，可切换 LLM provider）。

用法:
    python generate_note.py \
        --srt "Y:/.../Lesson 1.srt" \
        --ppt "Y:/.../Lesson 1.pptx" \
        --meta '{"title":"...","course":"...","week":1,"lesson":1}' \
        --output "/path/to/deep-scribe/AI-Evals-Course/Week-01/Lesson-01.md"

依赖:
    pip install python-pptx requests
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests
from pptx import Presentation  # type: ignore

CONFIG_PATH = Path.home() / ".config" / "video-notes" / ".env"
PROMPT_PATH = Path(__file__).parent / "prompts" / "course_lesson_system.md"

# --- LLM provider 配置 ------------------------------------------------------
# 默认走 DeepSeek（按量付费）。要切 Kimi / MiniMax 的 Coding Plan，或任何
# OpenAI 兼容端点，只需在 ~/.config/video-notes/.env 里设置：
#     NOTES_PROVIDER=kimi      # kimi / minimax / deepseek（默认）
#     KIMI_API_KEY=sk-...      # 对应 provider 的 key（或用 NOTES_API_KEY 通用名）
# 可选覆盖（优先级高于 preset）：NOTES_API_URL / NOTES_MODEL。
# 兼容性设计：load_env() 会把激活 provider 的 key 注入 legacy 变量
# DEEPSEEK_API_KEY，call_deepseek() 内部解析实际请求的 url/model ——
# 所有老脚本（传 env["DEEPSEEK_API_KEY"]、用默认 MODEL）无需改动即可切换。
PROVIDERS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "url": "https://api.deepseek.com/v1/chat/completions",
        "model": "deepseek-v4-pro",
        "key_envs": ("NOTES_API_KEY", "DEEPSEEK_API_KEY"),
    },
    "kimi": {
        # Kimi Code（Coding Plan 会员）OpenAI 兼容端点，key 在 Kimi Code 控制台申请。
        # 模型档位（会员等级决定可用性）：
        #   k3 / k3-256k / kimi-for-coding / kimi-for-coding-highspeed
        # 详见 https://www.kimi.com/code/docs/en/
        "url": "https://api.kimi.com/coding/v1/chat/completions",
        "model": "kimi-for-coding",
        "key_envs": ("NOTES_API_KEY", "KIMI_API_KEY", "MOONSHOT_API_KEY"),
        # kimi-for-coding 只接受 temperature=1（传 0.3 会 400 invalid temperature，
        # 2026-09-06 实测），在此声明 provider 级覆盖，调用点温度参数被忽略。
        "temperature": 1.0,
    },
    "minimax": {
        # MiniMax Coding Plan（sk-cp key，注意国内/国际站域名要和 key 所属站一致）。
        # 模型见 https://platform.minimax.io/docs/api-reference/text-chat-openai
        #   MiniMax-M3 / MiniMax-M2.7[-highspeed] / MiniMax-M2.5[-highspeed] / ...
        "url": "https://api.minimaxi.com/v1/chat/completions",
        "model": "MiniMax-M2.7",
        "key_envs": ("NOTES_API_KEY", "MINIMAX_API_KEY"),
    },
}

# legacy 常量：老脚本 `from generate_note import MODEL` 仍在用，保持不变。
MODEL = PROVIDERS["deepseek"]["model"]

# 这些 provider 都是国内 API，强制直连、绕过系统代理（127.0.0.1:10809 代理
# 不稳定会导致连接失败）。trust_env=False 让 requests 忽略 HTTP_PROXY/
# HTTPS_PROXY/NO_PROXY 等代理环境变量。
_LLM_SESSION = requests.Session()
_LLM_SESSION.trust_env = False

# 个别 OpenAI 兼容端点不接受 stream_options(include_usage)；首次遇到 400 会
# 自动去掉该参数重发一次，之后整个进程都不再带（自愈，无需配置）。
_STREAM_OPTIONS_OK = True


def _getenv(env: dict[str, str] | None, name: str) -> str | None:
    """os.environ 优先于 .env 文件解析结果（方便临时用 shell 覆盖）。"""
    v = os.environ.get(name)
    if v:
        return v
    if env is not None:
        return env.get(name)
    return None


def _read_env_file() -> dict[str, str]:
    env: dict[str, str] = {}
    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def resolve_llm_config(env: dict[str, str] | None = None) -> dict[str, str | None]:
    """解析当前激活的 (provider, url, model, api_key)。

    env 传 None 时自动读 .env 文件；os.environ 优先于文件内容。
    """
    if env is None:
        env = _read_env_file()
    provider = (_getenv(env, "NOTES_PROVIDER") or "deepseek").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(
            f"NOTES_PROVIDER={provider!r} 未知（可选：{'/'.join(PROVIDERS)}），"
            f"检查 ~/.config/video-notes/.env 或环境变量"
        )
    preset = PROVIDERS[provider]
    url = _getenv(env, "NOTES_API_URL")
    if not url and provider == "deepseek":
        # legacy：README 早期版本就写了 DEEPSEEK_BASE_URL，这里让它真正生效
        base = _getenv(env, "DEEPSEEK_BASE_URL")
        if base:
            url = base.rstrip("/") + "/v1/chat/completions"
    model = _getenv(env, "NOTES_MODEL") or preset["model"]
    api_key = next(
        (k for k in (_getenv(env, name) for name in preset["key_envs"]) if k),
        None,
    )
    return {
        "provider": provider,
        "url": url or preset["url"],
        "model": model,
        "api_key": api_key,
    }


def load_env() -> dict[str, str]:
    env = _read_env_file()

    # 注入统一变量 + legacy 别名：所有老调用点传的是 env["DEEPSEEK_API_KEY"]，
    # 切换 provider 后这个变量会被填成激活 provider 的 key，老脚本零改动。
    cfg = resolve_llm_config(env)
    env["LLM_PROVIDER"] = str(cfg["provider"])
    env["LLM_API_URL"] = str(cfg["url"])
    env["LLM_MODEL"] = str(cfg["model"])
    env["NOTES_API_KEY"] = cfg["api_key"] or ""
    env["DEEPSEEK_API_KEY"] = cfg["api_key"] or ""  # legacy 别名
    return env


STEP_CUE_SECONDS = 8


def parse_srt(srt_path: Path, group_seconds: int = 60) -> str:
    """Label each fixed-length time bucket with its first cue's actual start."""
    if group_seconds <= 0:
        raise ValueError("group_seconds must be positive")
    text = srt_path.read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", text.strip())
    out: list[str] = []
    current_group: int | None = None
    timestamp = ""
    buf: list[str] = []
    for b in blocks:
        lines = b.strip().split("\n")
        if len(lines) < 3:
            continue
        m = re.match(
            r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})",
            lines[1],
        )
        if not m:
            continue
        hours, minutes, seconds = map(int, m.group(1, 2, 3))
        group = (hours * 3600 + minutes * 60 + seconds) // group_seconds
        if group != current_group:
            if buf:
                out.append(f"[{timestamp}] " + " ".join(buf))
                buf.clear()
            current_group = group
            timestamp = f"{minutes:02d}:{seconds:02d}"
            if hours:
                timestamp = f"{hours}:{timestamp}"
        buf.append(" ".join(lines[2:]).strip())
    if buf:
        out.append(f"[{timestamp}] " + " ".join(buf))
    return "\n".join(out)


def parse_ppt(pptx_path: Path) -> str:
    """Extract text from PPT, slide by slide."""
    p = Presentation(str(pptx_path))
    out: list[str] = [f"=== PPT: {len(p.slides)} slides ==="]
    for i, slide in enumerate(p.slides, 1):
        texts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    txt = "".join(r.text for r in para.runs).strip()
                    if txt:
                        texts.append(txt)
        if texts:
            out.append(f"\n--- Slide {i} ---")
            out.extend(texts)
    return "\n".join(out)


def build_user_prompt(
    srt_text: str, ppt_text: str | None, meta: dict[str, Any]
) -> str:
    parts: list[str] = []
    parts.append("# 本节课元数据")
    parts.append(json.dumps(meta, ensure_ascii=False, indent=2))
    parts.append("")
    if ppt_text:
        parts.append("# PPT 课件内容（结构）")
        parts.append(ppt_text)
        parts.append("")
    parts.append("# 视频字幕（口播全文，带 [MM:SS] 时间戳）")
    parts.append(srt_text)
    parts.append("")
    parts.append(
        "# 任务\n"
        "基于上面 PPT + 字幕，生成一份超级详细、详略得当的中文学习笔记。\n"
        "严格遵循系统消息里定义的格式和质量要求。\n"
        "所有时间戳保留原 [MM:SS] 形式，方便回看视频。\n"
        "讲师亲历故事（war story）、案例、代码示例、决策清单必须完整保留。\n"
        "不要省略任何技术点。"
    )
    return "\n".join(parts)


def call_deepseek(
    api_key: str | None = None,
    system_prompt: str = "",
    user_prompt: str = "",
    model: str | None = None,
    temperature: float = 0.3,
    max_tokens: int = 16000,
    max_retries: int = 3,
) -> tuple[str, dict[str, Any]]:
    """Call the active LLM provider (OpenAI-compatible) with streaming + retry.

    - api_key/model 传 None → 自动用 resolve_llm_config() 的结果；
    - 传了旧默认模型名 "deepseek-v4-pro"（如老脚本 import MODEL 当默认值）
      会被重映射到当前 provider 的默认模型，调用点无需改动；
    - Retries up to max_retries times, halving max_tokens each retry to finish
      faster and avoid proxy idle timeouts.
    """
    cfg = resolve_llm_config()
    # provider 声明了 temperature 覆盖（如 kimi-for-coding 只允许 1）则以它为准
    _t_override = PROVIDERS[str(cfg["provider"])].get("temperature")
    if _t_override is not None:
        temperature = float(_t_override)
    if not api_key:
        api_key = cfg["api_key"]
    if not api_key:
        key_envs = PROVIDERS[str(cfg["provider"])]["key_envs"]
        raise ValueError(
            f"provider {cfg['provider']} 缺少 API key：请在 "
            f"~/.config/video-notes/.env 或环境变量里设置 {' 或 '.join(key_envs)}"
        )
    if model is None or model == PROVIDERS["deepseek"]["model"]:
        model = str(cfg["model"])
    api_url = str(cfg["url"])

    token_steps = [max_tokens]
    t = max_tokens
    for _ in range(max_retries):
        t = max(t // 2, 4000)
        token_steps.append(t)

    last_error: Exception | None = None
    for attempt, cur_tokens in enumerate(token_steps):
        if attempt > 0:
            print(f"      ↩️  Retry {attempt}/{max_retries} (max_tokens={cur_tokens})...")
        try:
            return _call_deepseek_once(
                api_key, system_prompt, user_prompt,
                model=model, temperature=temperature,
                max_tokens=cur_tokens, api_url=api_url,
            )
        # ReadTimeout/Timeout 也纳入 retry：连接 hang（代理掐流）时缩短的 read
        # timeout 会快速抛 ReadTimeout，重连后通常即可成功，避免单篇拖垮整门课。
        except (ConnectionError, requests.ConnectionError,
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.ReadTimeout,
                requests.exceptions.Timeout) as e:
            last_error = e
            print(f"      ⚠️  Connection dropped/timeout: {str(e)[:80]}")
            continue
    raise last_error  # type: ignore[misc]


def _call_deepseek_once(
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    model: str,
    temperature: float = 0.3,
    max_tokens: int = 16000,
    api_url: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Single streaming call against any OpenAI-compatible endpoint."""
    global _STREAM_OPTIONS_OK
    url = api_url or str(resolve_llm_config()["url"])
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    if _STREAM_OPTIONS_OK:
        payload["stream_options"] = {"include_usage": True}
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    t0 = time.time()
    # timeout=(connect, read)：stream 模式下 read=两个 chunk 间最大间隔。
    # 180s 足以区分"推理模型思考静默"与"代理掐流 hang"（正常 token 间隔 <1s）。
    # 原值 900s 会让连接 hang 时干等 15min，拖垮整门课（jing03 Phase2 卡死根因）。
    resp = _LLM_SESSION.post(url, headers=headers, json=payload, timeout=(30, 180), stream=True)
    if (resp.status_code == 400 and _STREAM_OPTIONS_OK
            and "stream_options" in resp.text):
        # 端点不认 stream_options：去掉重发一次，并记住（自愈）。
        _STREAM_OPTIONS_OK = False
        payload.pop("stream_options", None)
        resp = _LLM_SESSION.post(url, headers=headers, json=payload, timeout=(30, 180), stream=True)
    if resp.status_code == 400 and "temperature" in resp.text:
        # 端点只接受特定温度（如 kimi-for-coding 仅允许 1）：改成 1 重发（自愈）。
        payload["temperature"] = 1.0
        resp = _LLM_SESSION.post(url, headers=headers, json=payload, timeout=(30, 180), stream=True)
    try:
        resp.raise_for_status()
    except requests.HTTPError as e:
        # 透出响应体：400 的 "invalid temperature" 之类原因不再被吞（2026-09-06 排障教训）
        raise requests.HTTPError(f"{e} — body: {resp.text[:200]}") from e

    content_parts: list[str] = []
    usage: dict[str, Any] = {}
    finish_reason: str | None = None
    chunks_received = 0
    last_progress = time.time()
    # 2026-11-23 挂流修复：服务器只发保活空行时，requests 的 read timeout
    # 永不触发（每个空行都重置计时），iter_lines 无限等 → 整批 290 篇笔记
    # 全部卡死在首个流式响应、20min 被 idle-kill。两道闸：
    #   ① 墙钟上限（默认 900s，env NOTES_STREAM_MAX_SEC 可调）——到点主动
    #     抛 ReadTimeout，让 call_deepseek 既有重试链接管；
    #   ② 心跳打印挪到空行过滤之前——空行保活也算"活着"，队列 20min 杀手
    #     看得到输出就不会误杀慢而活的调用。
    stream_deadline = t0 + float(os.environ.get("NOTES_STREAM_MAX_SEC", "900"))

    for line in resp.iter_lines(decode_unicode=True):
        now = time.time()
        if now - last_progress > 30:
            elapsed_so_far = round(now - t0, 1)
            print(f"      ... streaming ({chunks_received} chunks, "
                  f"{len(content_parts)} chars, {elapsed_so_far}s)")
            last_progress = now
        if now > stream_deadline:
            resp.close()
            raise requests.exceptions.ReadTimeout(
                f"stream wall-clock exceeded: {chunks_received} chunks in "
                f"{round(now - t0, 1)}s (limit {round(stream_deadline - t0)}s)")
        if not line:
            continue
        if not line.startswith("data: "):
            continue
        data_str = line[len("data: "):]
        if data_str.strip() == "[DONE]":
            break
        try:
            data = json.loads(data_str)
        except json.JSONDecodeError:
            continue

        chunks_received += 1
        last_progress = now

        choices = data.get("choices", [])
        if choices:
            delta = choices[0].get("delta", {})
            if "content" in delta and delta["content"]:
                content_parts.append(delta["content"])
            if choices[0].get("finish_reason"):
                finish_reason = choices[0]["finish_reason"]

        if data.get("usage"):
            usage = data["usage"]

    elapsed = time.time() - t0
    usage["elapsed_seconds"] = round(elapsed, 1)
    usage["finish_reason"] = finish_reason
    usage["chunks_received"] = chunks_received
    return _strip_reasoning("".join(content_parts)), usage


def _strip_reasoning(text: str) -> str:
    """剥离推理模型内联在 content 里的 <think>…</think> 思维链。

    MiniMax M2.x 实测（2026-09-06）把 reasoning 直接内联进 content 开头；
    不剥会污染笔记正文/frontmatter。配对闭合的成对删；流被掐导致的
    未闭合残段（<think> 后再无 </think>）整段截掉并告警。
    """
    if "<think>" not in text:
        return text
    stripped = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.S)
    if "<think>" in stripped:  # 未闭合残段 = 流中断产物，直接截尾
        print("      ⚠️  未闭合 <think> 残段，已截尾")
        stripped = re.sub(r"<think>.*$", "", stripped, flags=re.S)
    return stripped.lstrip("\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--srt", required=True, help="Path to English .srt")
    ap.add_argument("--ppt", help="Path to .pptx (optional)")
    ap.add_argument("--meta", required=True, help="JSON string with lesson metadata")
    ap.add_argument("--output", required=True, help="Output .md path")
    ap.add_argument("--model", default=None,
                    help=f"Default: active provider's default (deepseek: {MODEL})")
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--max-tokens", type=int, default=32000)
    ap.add_argument("--save-raw", action="store_true", help="Save raw DeepSeek output")
    args = ap.parse_args()

    env = load_env()
    api_key = env.get("NOTES_API_KEY")
    if not api_key:
        print(f"ERROR: API key for provider '{env.get('LLM_PROVIDER', 'deepseek')}' "
              f"not set in ~/.config/video-notes/.env or environment",
              file=sys.stderr)
        return 1

    srt_path = Path(args.srt)
    if not srt_path.exists():
        print(f"ERROR: SRT not found: {srt_path}", file=sys.stderr)
        return 2

    print(f"[1/4] Parsing SRT: {srt_path.name}")
    srt_text = parse_srt(srt_path)
    print(f"      {len(srt_text)} chars, ~{len(srt_text)//4} tokens")

    ppt_text: str | None = None
    if args.ppt:
        ppt_path = Path(args.ppt)
        if ppt_path.exists():
            print(f"[2/4] Parsing PPT: {ppt_path.name}")
            ppt_text = parse_ppt(ppt_path)
            print(f"      {len(ppt_text)} chars")
        else:
            print(f"[!] PPT not found, skipping: {ppt_path}")
    else:
        print("[2/4] No PPT provided")

    meta = json.loads(args.meta)
    system_prompt = PROMPT_PATH.read_text(encoding="utf-8")
    user_prompt = build_user_prompt(srt_text, ppt_text, meta)

    model_name = args.model or env.get("LLM_MODEL", MODEL)
    print(f"[3/4] Calling {model_name} via {env.get('LLM_PROVIDER', 'deepseek')} "
          f"({len(user_prompt)} chars input)...")
    content, usage = call_deepseek(
        api_key=api_key,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=args.model,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
    )
    print(f"      Done in {usage.get('elapsed_seconds')}s")
    print(f"      Tokens: prompt={usage.get('prompt_tokens')} "
          f"completion={usage.get('completion_tokens')} "
          f"reasoning={usage.get('completion_tokens_details', {}).get('reasoning_tokens')}")

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    print(f"[4/4] Saved: {output}")

    if args.save_raw:
        raw_path = output.with_suffix(".raw.md")
        raw_path.write_text(content, encoding="utf-8")

    # Save usage stats alongside
    stats_path = output.with_suffix(".usage.json")
    stats_path.write_text(
        json.dumps({**usage, "model": model_name, "output_file": str(output)},
                   indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
