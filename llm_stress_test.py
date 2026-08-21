#!/usr/bin/env python3
"""OpenAI-compatible LLM stress test with Markdown/JSON reports.

Example:
  python3 llm_stress_test.py --model gpt-4.1-mini \
    --requests 50 --concurrency 5
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import csv
import json
import os
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_PROMPTS = [
    {
        "id": "math_cn",
        "prompt": "只回答最终数字：17 + 25 * 2 = ?",
        "expect": r"\b67\b",
    },
    {
        "id": "format_json",
        "prompt": '返回严格 JSON，不要解释：{"city":"杭州","weather":"晴"}',
        "expect": r'"city"\s*:\s*"杭州"',
    },
    {
        "id": "reasoning_short",
        "prompt": "用一句中文解释为什么压测大模型要看 P95 延迟。",
        "expect": r"P95|95|长尾|平均",
    },
    {
        "id": "stability",
        "prompt": "请只输出四个字：稳定测试",
        "expect": r"稳定测试",
    },
]


@dataclass
class Result:
    ok: bool
    prompt_id: str
    latency_s: float
    first_chunk_s: float
    ttft_s: float
    status: int | None
    prompt_tokens: int
    cached_tokens: int
    tokens_out: int
    matched: bool
    error: str
    text: str


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    idx = (len(values) - 1) * pct
    lower = int(idx)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (idx - lower)


def load_prompts(path: str | None) -> list[dict[str, str]]:
    if not path:
        return DEFAULT_PROMPTS
    prompts = []
    with open(path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if "id" not in item or "prompt" not in item:
                raise ValueError(f"{path}:{line_no} must contain id and prompt")
            prompts.append(item)
    if not prompts:
        raise ValueError(f"{path} has no prompts")
    return prompts


def cached_token_count(usage: dict[str, Any]) -> int:
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    return int(details.get("cached_tokens") or usage.get("cached_tokens") or 0)


def normalize_base_url(url: str) -> str:
    url = url.rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/v1"):
        return f"{url}/chat/completions"
    return f"{url}/v1/chat/completions"


def call_model(args: argparse.Namespace, prompt: str, started: float) -> tuple[int | None, str, int, int, int, float, float]:
    if args.mock:
        first_chunk_s = 0.0
        ttft_s = 0.0
        if args.stream:
            time.sleep(random.uniform(0.02, 0.05))
            first_chunk_s = time.perf_counter() - started
            time.sleep(random.uniform(0.03, 0.08))
            ttft_s = time.perf_counter() - started
            time.sleep(random.uniform(0.03, 0.08))
        else:
            time.sleep(random.uniform(0.05, 0.18))
        prompt_tokens = max(1, len(prompt))
        cached_tokens = prompt_tokens // 2
        if "17 + 25" in prompt:
            return 200, "67", prompt_tokens, cached_tokens, 1, first_chunk_s, ttft_s
        if "JSON" in prompt:
            return 200, '{"city":"杭州","weather":"晴"}', prompt_tokens, cached_tokens, 4, first_chunk_s, ttft_s
        if "P95" in prompt:
            return 200, "P95 延迟能反映大多数请求的尾部等待时间。", prompt_tokens, cached_tokens, 19, first_chunk_s, ttft_s
        return 200, "稳定测试", prompt_tokens, cached_tokens, 4, first_chunk_s, ttft_s

    payload = {
        "model": args.model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": args.temperature,
        "max_tokens": args.max_tokens,
        "stream": args.stream,
    }
    if args.stream:
        payload["stream_options"] = {"include_usage": True}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if args.api_key:
        headers["Authorization"] = f"Bearer {args.api_key}"
    req = urllib.request.Request(args.base_url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=args.timeout) as resp:
        if args.stream:
            return read_stream(resp, started)
        body = json.loads(resp.read().decode("utf-8"))

    message = body["choices"][0].get("message") or {}
    text = message.get("content") or ""
    usage = body.get("usage", {})
    tokens_out = usage.get("completion_tokens") or len(text.split())
    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    return resp.status, text, prompt_tokens, cached_token_count(usage), int(tokens_out), 0.0, 0.0


def read_stream(resp: Any, started: float) -> tuple[int | None, str, int, int, int, float, float]:
    text_parts: list[str] = []
    first_chunk_s = 0.0
    ttft_s = 0.0
    usage: dict[str, Any] = {}
    while True:
        raw = resp.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        if not first_chunk_s:
            first_chunk_s = time.perf_counter() - started
        chunk = json.loads(data)
        if chunk.get("usage"):
            usage = chunk["usage"]
        for choice in chunk.get("choices", []):
            delta = choice.get("delta") or {}
            piece = delta.get("content") or ""
            visible_or_reasoning = piece or delta.get("reasoning_content") or ""
            if visible_or_reasoning and not ttft_s:
                ttft_s = time.perf_counter() - started
            if piece:
                text_parts.append(piece)

    text = "".join(text_parts)
    tokens_out = usage.get("completion_tokens") or len(text.split())
    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    return resp.status, text, prompt_tokens, cached_token_count(usage), int(tokens_out), first_chunk_s, ttft_s


def run_one(args: argparse.Namespace, prompt: dict[str, str]) -> Result:
    start = time.perf_counter()
    try:
        status, text, prompt_tokens, cached_tokens, tokens_out, first_chunk_s, ttft_s = call_model(args, prompt["prompt"], start)
        latency = time.perf_counter() - start
        expect = prompt.get("expect")
        matched = bool(re.search(expect, text, re.I | re.S)) if expect else bool(text.strip())
        return Result(True, prompt["id"], latency, first_chunk_s, ttft_s, status, prompt_tokens, cached_tokens, tokens_out, matched, "", text)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        return Result(False, prompt["id"], time.perf_counter() - start, 0.0, 0.0, e.code, 0, 0, 0, False, body, "")
    except Exception as e:  # noqa: BLE001 - report every failed request.
        return Result(False, prompt["id"], time.perf_counter() - start, 0.0, 0.0, None, 0, 0, 0, False, str(e), "")


def summarize(results: list[Result], elapsed_s: float) -> dict[str, Any]:
    latencies = [r.latency_s for r in results if r.ok]
    first_chunks = [r.first_chunk_s for r in results if r.ok and r.first_chunk_s > 0]
    ttfts = [r.ttft_s for r in results if r.ok and r.ttft_s > 0]
    ok = sum(r.ok for r in results)
    matched = sum(r.ok and r.matched for r in results)
    tokens = sum(r.tokens_out for r in results)
    stream_seconds = sum(max(0.0, r.latency_s - r.ttft_s) for r in results if r.ok and r.ttft_s > 0)
    prompt_tokens = sum(r.prompt_tokens for r in results)
    cached_tokens = sum(r.cached_tokens for r in results)
    cache_hit_requests = sum(r.ok and r.cached_tokens > 0 for r in results)
    by_prompt: dict[str, list[Result]] = {}
    for result in results:
        by_prompt.setdefault(result.prompt_id, []).append(result)

    prompt_stats = {}
    for prompt_id, items in by_prompt.items():
        texts = [re.sub(r"\s+", " ", r.text.strip()) for r in items if r.ok]
        prompt_stats[prompt_id] = {
            "requests": len(items),
            "success_rate": sum(r.ok for r in items) / len(items),
            "match_rate": sum(r.ok and r.matched for r in items) / len(items),
            "unique_outputs": len(set(texts)),
            "sample": texts[0][:160] if texts else "",
        }

    return {
        "requests": len(results),
        "success_rate": ok / len(results) if results else 0,
        "match_rate": matched / len(results) if results else 0,
        "cache_hit_rate": cache_hit_requests / ok if ok else 0,
        "cache_token_rate": cached_tokens / prompt_tokens if prompt_tokens else 0,
        "prompt_tokens": prompt_tokens,
        "cached_tokens": cached_tokens,
        "output_tokens": tokens,
        "total_tokens": prompt_tokens + tokens,
        "avg_output_tokens": tokens / ok if ok else 0,
        "elapsed_s": elapsed_s,
        "throughput_rps": len(results) / elapsed_s if elapsed_s else 0,
        "tokens_per_s": tokens / elapsed_s if elapsed_s else 0,
        "stream_tokens_per_s": tokens / stream_seconds if stream_seconds else 0,
        "e2e_ms_per_output_token": (sum(r.latency_s for r in results if r.ok) * 1000 / tokens) if tokens else 0,
        "stream_ms_per_output_token": (stream_seconds * 1000 / tokens) if tokens and stream_seconds else 0,
        "latency_avg_s": statistics.mean(latencies) if latencies else 0,
        "latency_p50_s": percentile(latencies, 0.50),
        "latency_p90_s": percentile(latencies, 0.90),
        "latency_p95_s": percentile(latencies, 0.95),
        "latency_p99_s": percentile(latencies, 0.99),
        "first_chunk_avg_s": statistics.mean(first_chunks) if first_chunks else 0,
        "first_chunk_p95_s": percentile(first_chunks, 0.95),
        "ttft_avg_s": statistics.mean(ttfts) if ttfts else 0,
        "ttft_p95_s": percentile(ttfts, 0.95),
        "errors": error_counts(results),
        "by_prompt": prompt_stats,
    }


def error_counts(results: list[Result]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in results:
        if r.ok:
            continue
        key = f"HTTP {r.status}" if r.status else r.error[:80]
        counts[key] = counts.get(key, 0) + 1
    return counts


def verdict(summary: dict[str, Any], p95_target: float, min_match_rate: float) -> str:
    failed = []
    if summary["success_rate"] < 0.99:
        failed.append("成功率低于 99%")
    if summary["match_rate"] < min_match_rate:
        failed.append(f"效果命中率低于 {min_match_rate:.0%}")
    if summary["latency_p95_s"] > p95_target:
        failed.append(f"P95 延迟超过 {p95_target:.2f}s")
    return "通过" if not failed else "需关注：" + "；".join(failed)


def write_reports(
    out_dir: Path,
    args: argparse.Namespace,
    summary: dict[str, Any],
    results: list[Result],
) -> tuple[Path, Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    json_path = out_dir / f"llm-benchmark-{stamp}.json"
    csv_path = out_dir / f"llm-benchmark-{stamp}.csv"
    md_path = out_dir / f"llm-benchmark-{stamp}.md"

    payload = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "model": args.model,
        "base_url": args.base_url,
        "stream": args.stream,
        "concurrency": args.concurrency,
        "temperature": args.temperature,
        "summary": summary,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "ok",
            "prompt_id",
            "latency_s",
            "first_chunk_s",
            "ttft_s",
            "status",
            "prompt_tokens",
            "cached_tokens",
            "tokens_out",
            "matched",
            "error",
            "text",
        ])
        for r in results:
            writer.writerow([
                r.ok,
                r.prompt_id,
                f"{r.latency_s:.4f}",
                f"{r.first_chunk_s:.4f}",
                f"{r.ttft_s:.4f}",
                r.status,
                r.prompt_tokens,
                r.cached_tokens,
                r.tokens_out,
                r.matched,
                r.error,
                r.text,
            ])

    lines = [
        "# 大模型压测报告",
        "",
        f"- 模型：`{args.model}`",
        f"- 接口：`{args.base_url}`",
        f"- 模式：{'流式' if args.stream else '非流式'}",
        f"- 请求数：{summary['requests']}",
        f"- 并发数：{args.concurrency}",
        f"- 结论：**{verdict(summary, args.p95_target, args.min_match_rate)}**",
        "",
        "## 核心指标",
        "",
        "| 指标 | 数值 |",
        "| --- | ---: |",
        f"| 成功率 | {summary['success_rate']:.2%} |",
        f"| 效果命中率 | {summary['match_rate']:.2%} |",
        f"| 缓存命中请求率 | {summary['cache_hit_rate']:.2%} |",
        f"| 缓存 token 命中率 | {summary['cache_token_rate']:.2%} |",
        f"| 输入 token | {summary['prompt_tokens']} |",
        f"| 输出 token | {summary['output_tokens']} |",
        f"| 总 token | {summary['total_tokens']} |",
        f"| 平均输出 token/请求 | {summary['avg_output_tokens']:.2f} |",
        f"| 缓存命中 token | {summary['cached_tokens']} |",
        f"| 吞吐 | {summary['throughput_rps']:.2f} req/s |",
        f"| 输出速度 | {summary['tokens_per_s']:.2f} token/s |",
        f"| 平均延迟 | {summary['latency_avg_s']:.3f}s |",
        f"| P50 延迟 | {summary['latency_p50_s']:.3f}s |",
        f"| P90 延迟 | {summary['latency_p90_s']:.3f}s |",
        f"| P95 延迟 | {summary['latency_p95_s']:.3f}s |",
        f"| P99 延迟 | {summary['latency_p99_s']:.3f}s |",
        f"| 端到端 TPOT | {summary['e2e_ms_per_output_token']:.2f} ms/token |",
    ]
    if args.stream:
        lines += [
            f"| 首包平均延迟 | {summary['first_chunk_avg_s']:.3f}s |",
            f"| 首包 P95 延迟 | {summary['first_chunk_p95_s']:.3f}s |",
            f"| 首 token 平均延迟 | {summary['ttft_avg_s']:.3f}s |",
            f"| 首 token P95 延迟 | {summary['ttft_p95_s']:.3f}s |",
            f"| 流式生成速度 | {summary['stream_tokens_per_s']:.2f} token/s |",
            f"| 流式 TPOT | {summary['stream_ms_per_output_token']:.2f} ms/token |",
        ]
    lines += [
        "",
        "## 稳定性",
        "",
        "| Prompt | 请求数 | 成功率 | 命中率 | 输出版本数 | 样例 |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for prompt_id, item in summary["by_prompt"].items():
        sample = str(item["sample"]).replace("|", "\\|")
        lines.append(
            f"| {prompt_id} | {item['requests']} | {item['success_rate']:.2%} | "
            f"{item['match_rate']:.2%} | {item['unique_outputs']} | {sample} |"
        )
    if summary["errors"]:
        lines += ["", "## 错误分布", ""]
        for err, count in summary["errors"].items():
            lines.append(f"- {err}: {count}")
    lines += [
        "",
        "## 说明",
        "",
        "- 效果命中率来自每条用例的 `expect` 正则；更严肃的质量评估可把人工标注或评测模型接到这里。",
        "- 流式首包延迟是收到第一条 SSE 数据的时间；首 token 延迟是收到第一段可见文本或 reasoning 增量的时间。",
        "- 缓存命中读取 `usage.prompt_tokens_details.cached_tokens`，兼容部分接口的 `usage.input_tokens_details.cached_tokens` / `usage.cached_tokens`。",
        "- 输出版本数越高，代表同一用例返回越不稳定；对创意类任务不一定是坏事。",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, json_path, csv_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stress test an OpenAI-compatible chat model.")
    parser.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1/chat/completions"))
    parser.add_argument("--api-key", default=os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY"))
    parser.add_argument("--no-api-key", action="store_true", help="Call an internal endpoint without Authorization.")
    parser.add_argument("--model", default=os.getenv("LLM_MODEL", "mock-model"))
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--stream", action="store_true", help="Use streaming SSE responses and report TTFT.")
    parser.add_argument("--prompts", help="JSONL file: {id,prompt,expect?} per line")
    parser.add_argument("--out-dir", default="reports")
    parser.add_argument("--p95-target", type=float, default=5.0)
    parser.add_argument("--min-match-rate", type=float, default=0.95)
    parser.add_argument("--mock", action="store_true", help="Use a local fake model for report/self-check.")
    args = parser.parse_args()
    if args.requests < 1 or args.concurrency < 1:
        parser.error("--requests and --concurrency must be positive")
    if not args.mock and not args.no_api_key and not args.api_key:
        parser.error("set LLM_API_KEY/OPENAI_API_KEY or pass --mock")
    args.base_url = normalize_base_url(args.base_url)
    return args


def main() -> int:
    args = parse_args()
    prompts = load_prompts(args.prompts)
    planned = [prompts[i % len(prompts)] for i in range(args.requests)]

    started = time.perf_counter()
    with futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        results = list(pool.map(lambda p: run_one(args, p), planned))
    elapsed = time.perf_counter() - started

    summary = summarize(results, elapsed)
    md_path, json_path, csv_path = write_reports(Path(args.out_dir), args, summary, results)
    print(f"Report: {md_path}")
    print(f"JSON:   {json_path}")
    print(f"CSV:    {csv_path}")
    print(f"Verdict: {verdict(summary, args.p95_target, args.min_match_rate)}")
    return 0 if summary["success_rate"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
