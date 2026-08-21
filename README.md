# ModelForge

ModelForge 是一个零第三方依赖的 Python 大模型压测工具，用于测试 OpenAI Chat Completions 兼容接口的可用性、延迟、吞吐和输出质量。

## 功能

- 并发请求与流式请求压测
- P50、P95、P99 延迟和吞吐量统计
- 流式首包延迟与首 Token 延迟（TTFT）
- Token 生成速率与 Prompt Cache 命中统计
- 正则校验输出，统计任务命中率和稳定性
- 输出 Markdown、JSON、CSV 和 HTML 图表报告
- 内置 Mock 模式，无需模型服务即可自检

## 环境要求

- Python 3.10 或更高版本
- 一个 OpenAI Chat Completions 兼容接口；仅使用 Mock 模式时不需要

项目只使用 Python 标准库，无需安装依赖。

## 快速开始

先用 Mock 模式验证工具：

```bash
python3 llm_stress_test.py --mock --requests 20 --concurrency 4
```

测试真实模型接口：

```bash
export LLM_API_KEY="your-api-key"
export LLM_BASE_URL="https://api.example.com/v1"
export LLM_MODEL="your-model"

python3 llm_stress_test.py \
  --requests 50 \
  --concurrency 5 \
  --stream
```

也可以直接传递配置，但不建议把 API Key 写进脚本或提交到版本库：

```bash
python3 llm_stress_test.py \
  --base-url "https://api.example.com/v1" \
  --api-key "your-api-key" \
  --model "your-model"
```

内网无鉴权接口可使用 `--no-api-key`。

## 基础压测

```bash
python3 llm_stress_test.py [选项]
```

常用参数：

| 参数 | 默认值 | 说明 |
| --- | ---: | --- |
| `--base-url` | OpenAI 接口 | API 地址；会自动补全 `/v1/chat/completions` |
| `--model` | `mock-model` | 模型名称 |
| `--requests` | `20` | 总请求数 |
| `--concurrency` | `4` | 并发数 |
| `--timeout` | `60` | 单次请求超时秒数 |
| `--max-tokens` | `256` | 最大输出 Token 数 |
| `--temperature` | `0.2` | 采样温度 |
| `--stream` | 关闭 | 启用 SSE 流式请求 |
| `--prompts` | 内置用例 | 自定义 JSONL 测试集 |
| `--out-dir` | `reports` | 报告输出目录 |
| `--p95-target` | `5.0` | P95 延迟目标，单位为秒 |
| `--min-match-rate` | `0.95` | 最低输出命中率 |
| `--mock` | 关闭 | 使用本地模拟模型 |

### 自定义测试集

创建一个 JSONL 文件，每行一个测试用例：

```jsonl
{"id":"math","prompt":"只回答结果：2 + 2 = ?","expect":"\\b4\\b"}
{"id":"format","prompt":"只输出 OK","expect":"^OK$"}
{"id":"free_text","prompt":"用一句话介绍杭州"}
```

其中：

- `id`：用例标识，必填
- `prompt`：发送给模型的内容，必填
- `expect`：校验输出的正则表达式，可选

运行：

```bash
python3 llm_stress_test.py --prompts prompts.jsonl --requests 100 --concurrency 10
```

## 行业混合压测

`industry_benchmark.py` 内置短问答、严格 JSON、代码、SQL、中文摘要、长上下文检索、长生成和安全边界等任务，并分别测试流式与非流式请求。

```bash
python3 industry_benchmark.py \
  --base-url "https://api.example.com/v1" \
  --model "your-model" \
  --concurrency-levels 1,4,8 \
  --requests-per-worker 12 \
  --out-dir reports/industry
```

总请求量按每个档位的 `并发数 × requests-per-worker` 计算。程序还会先执行预热请求，默认数量为 8。

## 生成 HTML 图表

行业压测完成后，将聚合 CSV 转换为图表报告：

```bash
python3 generate_chart_report.py \
  reports/industry/industry-benchmark-YYYYMMDD-HHMMSS.csv \
  --title "Your Model" \
  --out reports/industry/model-charts.html
```

如果不传 `--out`，HTML 文件会生成在 CSV 所在目录。

## 报告说明

基础压测每次生成三份报告：

- Markdown：适合直接阅读
- JSON：包含汇总数据和逐请求结果
- CSV：适合表格分析和二次处理

主要指标：

| 指标 | 含义 |
| --- | --- |
| Success Rate | HTTP 请求成功比例 |
| Match Rate | 输出符合 `expect` 规则的比例 |
| Throughput | 每秒完成的请求数 |
| P95 / P99 | 95% / 99% 请求在该时间内完成 |
| First Chunk | 收到第一条 SSE 数据的耗时 |
| TTFT | 收到第一段文本或推理内容的耗时 |
| Tokens/s | 总输出 Token 除以总测试时间 |
| Stream Tokens/s | 从首 Token 到流结束的生成速率 |
| Cache Token Rate | 输入 Token 中命中缓存的比例 |

## 安全建议

- 使用 `LLM_API_KEY` 或 `OPENAI_API_KEY` 环境变量保存密钥。
- 不要把真实密钥写入脚本、命令历史或提交到版本库。
- JSON 报告会保存模型响应正文，测试敏感数据前请确认报告的存储和访问范围。

