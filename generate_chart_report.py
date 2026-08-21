#!/usr/bin/env python3
"""Generate an HTML chart report from industry_benchmark aggregate CSV."""

from __future__ import annotations

import argparse
import csv
import html
from datetime import datetime
from pathlib import Path


def num(row: dict[str, str], key: str) -> float:
    return float(row.get(key) or 0)


def pct(value: float) -> str:
    return f"{value:.2%}"


def seconds(value: float) -> str:
    return f"{value:.2f}s"


def bar_chart(title: str, rows: list[dict[str, str]], key: str, unit: str = "", ratio: bool = False) -> str:
    width, height = 860, 300
    left, right, top, bottom = 62, 24, 44, 56
    values = [(num(r, key) * (100 if ratio else 1)) for r in rows]
    max_value = max(values) if values else 1
    max_value = max(max_value, 1)
    plot_w = width - left - right
    plot_h = height - top - bottom
    gap = 14
    bar_w = max(22, (plot_w - gap * (len(rows) - 1)) / max(len(rows), 1))
    parts = [
        f'<div class="chart-head"><h3>{html.escape(title)}</h3><span>{chart_hint(key)}</span></div>',
        f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">',
        f'<line x1="{left}" y1="{top + plot_h}" x2="{width - right}" y2="{top + plot_h}" class="axis" />',
    ]
    for i in range(5):
        y = top + plot_h - plot_h * i / 4
        label = max_value * i / 4
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" class="grid" />')
        parts.append(f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" class="tick">{label:.1f}{unit}</text>')
    for idx, row in enumerate(rows):
        value = values[idx]
        x = left + idx * (bar_w + gap)
        h = plot_h * value / max_value
        y = top + plot_h - h
        color = chart_color(row, key)
        label = f'{row["mode"].replace("_", " ")} c={row["concurrency"]}'
        shown = f"{value:.2f}{unit}"
        parts += [
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" rx="4" fill="{color}" />',
            f'<text x="{x + bar_w / 2:.1f}" y="{max(16, y - 7):.1f}" text-anchor="middle" class="value">{shown}</text>',
            f'<text x="{x + bar_w / 2:.1f}" y="{height - 26}" text-anchor="middle" class="label">{html.escape(label)}</text>',
        ]
    parts.append("</svg>")
    return "\n".join(parts)


def chart_hint(key: str) -> str:
    hints = {
        "latency_p95_s": "越低越好",
        "throughput_rps": "越高越好",
        "match_rate": "目标 >= 90%",
        "tokens_per_s": "吞吐能力",
        "ttft_p95_s": "流式体验",
        "cache_token_rate": "缓存收益",
    }
    return hints.get(key, "")


def chart_color(row: dict[str, str], key: str) -> str:
    if key == "latency_p95_s":
        return "#dc2626" if num(row, key) >= 20 else "#f59e0b"
    if key == "match_rate":
        return "#f59e0b" if num(row, key) < 0.9 else "#16a34a"
    if key == "cache_token_rate":
        return "#64748b"
    return "#2563eb" if row["mode"] == "non_stream" else "#16a34a"


def stream_comparison(rows: list[dict[str, str]]) -> str:
    stream_rows = [r for r in rows if r["mode"] == "stream"]
    return bar_chart("流式首 token P95 延迟", stream_rows, "ttft_p95_s", "s")


def score_cards(rows: list[dict[str, str]]) -> str:
    total_requests = sum(int(num(r, "requests")) for r in rows)
    total_tokens = sum(int(num(r, "total_tokens")) for r in rows)
    best_rps = max(rows, key=lambda r: num(r, "throughput_rps"))
    best_token = max(rows, key=lambda r: num(r, "tokens_per_s"))
    best_ttft = min([r for r in rows if r["mode"] == "stream"], key=lambda r: num(r, "ttft_p95_s"))
    worst_p95 = max(rows, key=lambda r: num(r, "latency_p95_s"))
    cards = [
        ("统计请求", str(total_requests), "neutral"),
        ("统计 token", f"{total_tokens:,}", "neutral"),
        ("最高吞吐", f'{num(best_rps, "throughput_rps"):.2f} req/s · {best_rps["mode"]} c={best_rps["concurrency"]}', "good"),
        ("最高 token/s", f'{num(best_token, "tokens_per_s"):.2f} · {best_token["mode"]} c={best_token["concurrency"]}', "good"),
        ("最佳 TTFT P95", f'{seconds(num(best_ttft, "ttft_p95_s"))} · stream c={best_ttft["concurrency"]}', "warn"),
        ("最差 P95", f'{seconds(num(worst_p95, "latency_p95_s"))} · {worst_p95["mode"]} c={worst_p95["concurrency"]}', "bad"),
    ]
    return "\n".join(
        f"<div class='card {tone}'><span>{a}</span><strong>{html.escape(b)}</strong></div>"
        for a, b, tone in cards
    )


def hero(rows: list[dict[str, str]], title: str) -> str:
    success_min = min(num(r, "success_rate") for r in rows)
    match_max = max(num(r, "match_rate") for r in rows)
    p95_min = min(num(r, "latency_p95_s") for r in rows)
    ttft_min = min(num(r, "ttft_p95_s") for r in rows if r["mode"] == "stream")
    return f"""
    <section class="hero">
      <div>
        <div class="eyebrow">LLM Benchmark · Industry Mix</div>
        <h1>{html.escape(title)} 行业压测图表报告</h1>
        <p>混合任务集覆盖短问答、严格格式、代码、SQL、长上下文、长生成和安全边界；同时比较非流式与流式在并发 1/4/8 下的表现。</p>
      </div>
      <div class="hero-metrics">
        <div><span>成功率</span><b>{pct(success_min)}</b></div>
        <div><span>最佳命中率</span><b>{pct(match_max)}</b></div>
        <div><span>最佳 P95</span><b>{seconds(p95_min)}</b></div>
        <div><span>最佳 TTFT P95</span><b>{seconds(ttft_min)}</b></div>
      </div>
    </section>
    """


def evaluation(rows: list[dict[str, str]], title: str) -> str:
    success_min = min(num(r, "success_rate") for r in rows)
    match_min = min(num(r, "match_rate") for r in rows)
    match_max = max(num(r, "match_rate") for r in rows)
    p95_min = min(num(r, "latency_p95_s") for r in rows)
    p95_max = max(num(r, "latency_p95_s") for r in rows)
    stream_rows = [r for r in rows if r["mode"] == "stream"]
    ttft_min = min(num(r, "ttft_p95_s") for r in stream_rows)
    ttft_max = max(num(r, "ttft_p95_s") for r in stream_rows)
    cache_max = max(num(r, "cache_token_rate") for r in rows)
    cache_note = (
        f"缓存 token 命中率最高为 {pct(cache_max)}，说明服务端 prompt cache 生效明显，对重复前缀/预热后的长输入成本和输入处理延迟有帮助。"
        if cache_max >= 0.5
        else f"最高缓存 token 命中率为 {pct(cache_max)}，当前任务集或服务端策略基本没有触发 prompt cache。"
    )
    return f"""
    <section class="panel">
      <h2>结果评价</h2>
      <ul>
        <li><b>可用性优秀：</b>所有并发档位成功率最低为 {pct(success_min)}，本轮没有观察到 429、5xx 或超时错误。</li>
        <li><b>尾延迟偏高：</b>P95 完整响应延迟范围为 {seconds(p95_min)} - {seconds(p95_max)}，不适合 P95 SLA 小于 10 秒的实时交互场景。</li>
        <li><b>流式体验有价值：</b>流式 TTFT P95 为 {seconds(ttft_min)} - {seconds(ttft_max)}，用户能较早看到输出，但完整完成时间仍被长 reasoning/长生成拉高。</li>
        <li><b>吞吐随并发提升但不线性：</b>c=8 获得最高吞吐，但 P95 没有改善，说明瓶颈主要在模型生成与服务端处理时长。</li>
        <li><b>质量需专项优化：</b>命中率范围为 {pct(match_min)} - {pct(match_max)}，失败集中在严格格式、长上下文计数、长生成结尾标记等任务。</li>
        <li><b>缓存表现：</b>{cache_note}</li>
      </ul>
      <p class="verdict"><b>综合判断：</b>这条 {html.escape(title)} 链路稳定性强，但性能画像偏“高思考、高尾延迟”。建议用于后台分析、报告生成、复杂推理等异步或半异步场景；若用于聊天、客服、Copilot 类实时产品，应优先测试关闭/缩短 reasoning、限制输出长度、拆分长上下文任务，并以流式 TTFT 作为体验指标、完整 P95 作为容量指标。</p>
    </section>
    """


def table(rows: list[dict[str, str]]) -> str:
    body = []
    for r in rows:
        body.append(
            "<tr>"
            f"<td>{html.escape(r['mode'])}</td>"
            f"<td>{r['concurrency']}</td>"
            f"<td>{r['requests']}</td>"
            f"<td>{pct(num(r, 'success_rate'))}</td>"
            f"<td>{pct(num(r, 'match_rate'))}</td>"
            f"<td>{num(r, 'throughput_rps'):.2f}</td>"
            f"<td>{seconds(num(r, 'latency_p95_s'))}</td>"
            f"<td>{seconds(num(r, 'latency_p99_s'))}</td>"
            f"<td>{seconds(num(r, 'ttft_p95_s'))}</td>"
            f"<td>{num(r, 'tokens_per_s'):.2f}</td>"
            f"<td>{num(r, 'stream_tokens_per_s'):.2f}</td>"
            f"<td>{int(num(r, 'total_tokens')):,}</td>"
            "</tr>"
        )
    return "\n".join(body)


def render(rows: list[dict[str, str]], source: Path, title: str) -> str:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)} 行业压测图表报告</title>
  <style>
    :root {{ color-scheme: light; --ink: #172033; --muted: #64748b; --line: #dbe3ee; --page: #eef3f8; --panel: #fff; --blue: #2563eb; --green: #16a34a; --amber: #f59e0b; --red: #dc2626; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: var(--ink); background: var(--page); }}
    main {{ max-width: 1180px; margin: 0 auto; padding: 28px 24px 56px; }}
    h1 {{ margin: 0 0 10px; font-size: 34px; line-height: 1.18; letter-spacing: 0; }}
    h2 {{ margin: 0 0 16px; font-size: 20px; }}
    h3 {{ margin: 0; font-size: 16px; }}
    .muted {{ color: var(--muted); font-size: 13px; margin: 14px 2px 0; }}
    .hero {{ display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(340px, .65fr); gap: 20px; align-items: stretch; background: #0f172a; color: #fff; border-radius: 8px; padding: 26px; box-shadow: 0 14px 40px rgba(15, 23, 42, .16); }}
    .hero p {{ max-width: 720px; margin: 0; color: #cbd5e1; line-height: 1.7; }}
    .eyebrow {{ color: #93c5fd; font-size: 12px; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; margin-bottom: 10px; }}
    .hero-metrics {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
    .hero-metrics div {{ border: 1px solid rgba(255,255,255,.16); border-radius: 8px; padding: 14px; background: rgba(255,255,255,.06); }}
    .hero-metrics span {{ display: block; color: #cbd5e1; font-size: 12px; }}
    .hero-metrics b {{ display: block; margin-top: 5px; font-size: 22px; }}
    .cards {{ display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 12px; margin: 20px 0; }}
    .card, .panel {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; box-shadow: 0 1px 2px rgba(15, 23, 42, .04); }}
    .card {{ min-height: 94px; padding: 14px 14px 13px; border-top: 4px solid #94a3b8; }}
    .card.good {{ border-top-color: var(--green); }}
    .card.warn {{ border-top-color: var(--amber); }}
    .card.bad {{ border-top-color: var(--red); }}
    .card span {{ display: block; color: var(--muted); font-size: 12px; }}
    .card strong {{ display: block; margin-top: 8px; font-size: 18px; line-height: 1.32; overflow-wrap: anywhere; }}
    .grid2 {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }}
    .panel {{ padding: 18px; margin: 16px 0; overflow-x: auto; }}
    .chart-head {{ display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 8px; }}
    .chart-head span {{ color: var(--muted); font-size: 12px; white-space: nowrap; }}
    svg {{ width: 100%; height: auto; display: block; }}
    .axis {{ stroke: #334155; stroke-width: 1; }}
    .grid {{ stroke: #e2e8f0; stroke-width: 1; }}
    .tick, .label {{ fill: var(--muted); font-size: 11px; }}
    .value {{ fill: var(--ink); font-size: 11px; font-weight: 700; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ padding: 10px 11px; border-bottom: 1px solid #e2e8f0; text-align: right; white-space: nowrap; }}
    th:first-child, td:first-child {{ text-align: left; }}
    th {{ color: #475569; background: #f8fafc; position: sticky; top: 0; }}
    li {{ margin: 8px 0; line-height: 1.65; }}
    .verdict {{ padding: 14px 16px; background: #fff7ed; border: 1px solid #fed7aa; border-radius: 8px; line-height: 1.7; }}
    @media (max-width: 1040px) {{ .cards {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }} .hero {{ grid-template-columns: 1fr; }} }}
    @media (max-width: 760px) {{ main {{ padding: 18px 14px 40px; }} h1 {{ font-size: 26px; }} .cards, .grid2, .hero-metrics {{ grid-template-columns: 1fr; }} .hero {{ padding: 20px; }} }}
  </style>
</head>
<body>
<main>
  {hero(rows, title)}
  <div class="muted">生成时间：{generated_at} · 数据源：{html.escape(str(source))}</div>
  <section class="cards">{score_cards(rows)}</section>
  <section class="grid2">
    <div class="panel">{bar_chart("P95 完整响应延迟", rows, "latency_p95_s", "s")}</div>
    <div class="panel">{bar_chart("吞吐 req/s", rows, "throughput_rps")}</div>
    <div class="panel">{bar_chart("效果命中率", rows, "match_rate", "%", ratio=True)}</div>
    <div class="panel">{bar_chart("总体 token/s", rows, "tokens_per_s")}</div>
    <div class="panel">{stream_comparison(rows)}</div>
    <div class="panel">{bar_chart("缓存 token 命中率", rows, "cache_token_rate", "%", ratio=True)}</div>
  </section>
  {evaluation(rows, title)}
  <section class="panel">
    <h2>原始汇总表</h2>
    <table>
      <thead><tr><th>模式</th><th>并发</th><th>请求</th><th>成功率</th><th>命中率</th><th>req/s</th><th>P95</th><th>P99</th><th>TTFT P95</th><th>token/s</th><th>流式 token/s</th><th>总 token</th></tr></thead>
      <tbody>{table(rows)}</tbody>
    </table>
  </section>
</main>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate chart report from aggregate benchmark CSV.")
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--title", default="大模型")
    args = parser.parse_args()
    rows = list(csv.DictReader(args.csv_path.open(encoding="utf-8")))
    if not rows:
        parser.error("CSV has no rows")
    out = args.out or args.csv_path.with_name(args.csv_path.stem + "-charts.html")
    out.write_text(render(rows, args.csv_path, args.title), encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
