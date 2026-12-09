# 论文初筛与实验

正式日报显式使用 `qwen3.7-flash`、每批 10 篇、关闭思考、单次请求超时上限 90 秒及 8 分推荐阈值。全局请求数和时间预算仍按候选数量动态计算。每篇输入发送 `index`、`title` 和 `abstract`。编号从 1 开始，每次拆批后重新分配。模型返回 `{"papers": [{"index": 1, "score": 9, "reason": "中文理由", "title_zh": "中文标题"}]}`。达到推荐阈值时必须填写中文标题。每批必须覆盖所有输入编号，真实 arXiv ID、英文标题和公告日期均从本地输入取得。

`filter_papers(papers, client, config)` 接受含 `id`、`title`、`abstract` 及 `announcement_date` 的论文列表和 OpenAI 兼容客户端，返回可序列化的运行对象。`load_candidates(path)` 读取采集存档的 `papers`，保留新公告、交叉公告及官方列表补采记录，过滤修订公告，并按基础 ID 去重。实验与正式日报共用排序和版本选择：按公告日、基础 ID、版本号降序排列，每个基础 ID 选第一条。实验独立于正式交付状态。

## 实验命令

实验以存档为输入。下列命令使用配置的 `DASHSCOPE_API_KEY` 调用模型，并将结果写入新文件。实验入口不访问 arXiv，也不接入正式交付流程。

```sh
python -m paper_filter \
  --input data/arxiv/2026-12-08.json \
  --model qwen3.7-flash --batch-size 10 \
  --recommendation-threshold 8 --max-retries 2 \
  --output /tmp/filter-test.json
```

仅对支持此参数的模型显式传入 `--temperature`，省略时使用提供方默认值。成功落盘后，若仍有未完成评价的论文，命令以状态码 1 退出。原有实验输出文件会保留。

### 固定 40 篇的预实验

以下两条筛选命令使用同一个由 Git 提交固定的 2026-12-08 存档，并选取生产顺序中的前 40 篇。每次运行都会写到不同的新文件。命令会调用付费 API，本轮只用 Mock 验证相同的输入和分批。

```sh
pilot_dir=$(mktemp -d /tmp/paper-filter-pilot.XXXXXX)
git show 2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000:data/arxiv/2026-12-08.json > "$pilot_dir/input.json"

python -m paper_filter --input "$pilot_dir/input.json" --limit 40 \
  --model qwen3.7-flash --batch-size 40 --max-api-requests 8 --max-runtime-seconds 300 \
  --output "$pilot_dir/batch-40.json"

python -m paper_filter --input "$pilot_dir/input.json" --limit 40 \
  --model qwen3.7-flash --batch-size 10 --max-api-requests 8 --max-runtime-seconds 300 \
  --output "$pilot_dir/batch-10.json"

echo "$pilot_dir"
```

### 思考模式与请求超时

- `--enable-thinking default` 沿用服务端行为，省略请求中的 `enable_thinking`。设为 `true` 或 `false` 时，通过 DashScope OpenAI 兼容接口的 `extra_body` 发送布尔值。
- `--thinking-budget 512` 可选，必须为正整数，通过 `extra_body` 发送。显式关闭思考时禁止同时设置该值。模型不支持这些参数时，请求错误照常记录。
- `--request-timeout-seconds 120` 设置单次请求超时，默认 90 秒。每次调用实际使用该值和剩余筛选时间预算中的较小值。

例如，比较关闭思考后每批 40 篇的表现时，可在固定 40 篇预实验命令中加入 `--enable-thinking false --request-timeout-seconds 120`，并选择新输出文件。CLI 与通用 `FilterConfig` 的默认值仍为每批 40 篇、服务端默认思考模式及 90 秒单请求上限。

[DashScope 思考模式](https://help.aliyun.com/zh/model-studio/deep-thinking) · [OpenAI 兼容接口](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)

## 存档与统计

正式日报将评分存档写入 `data/paper-filter/<run_id>.json`，沿用工作流现有的 Git 持久化步骤。每次运行有独立 ID，记录全部分数、理由、失败原因、模型、Prompt 版本、时间、配置、请求次数和重试统计。失败记录的 `score` 是 `null`。`inputs` 按实际输入顺序列出基础 ID，以及标题和摘要各自的 UTF-8 SHA-256。CLI 还记录来源、输出路径和样本上限。运行 JSON 包含思考模式、思考预算、超时配置及实际使用的超时范围。`response_models` 汇总 API 返回的模型标识，服务端可能仅返回模型别名。用量字段中的 `total` 仅在该指标覆盖本轮全部请求时填写，`reported_total` 和 `reported_requests` 保留服务端实际返回的部分数据。思考 Token 可能已计入输出 Token。

[完整评分 JSON 示例](paper-filter-example.json) 由四篇合成论文和 Mock 模型生成，展示 3 分、7 分、9 分与失败状态，及批次拆分和未知用量。

## 重试与交付

单个批次尝试最多 `1 + max_retries` 次。输出持续无效时二分并重试，直到单篇。仅请求失败时，在有限重试后直接记录失败，避免服务故障时触发整棵拆批树。SDK 自动重试已关闭。设正常分批数为 B，默认请求预算为 `3B + 8` 与拆批理论上限中的较小值，v2.1 默认筛选时间预算为 `min(900, 90 + 60B)` 秒。263 篇的正式日报按 27 批计算，预算为 89 次请求和 900 秒。可通过 `--max-api-requests` 和 `--max-runtime-seconds` 覆盖。预算耗尽后保留已完成评价，剩余论文以明确的预算耗尽原因落盘。每次发请求前按剩余时间缩小 SDK 超时，SDK 分阶段超时与本地落盘仍可能让总墙钟时间超过预算。

飞书确认成功后，仅合并成功评价的 ID 到正式交付状态，包括低分论文。失败论文可在三公告日窗口内补筛。飞书成功后 Git 推送失败仍可能导致重推。若工作流在提交步骤前失败，本地运行 JSON 可能未进入仓库。

## 验证

```sh
python -m unittest discover -s tests -v
git diff --check
```

26 项测试通过，包含预算耗尽、正式交付隔离、排序一致性及思考参数与超时回归。真实的 2026-12-08 存档解析出 263 篇唯一候选。用 Mock 客户端按每批 10 篇运行实验，完成全部 263 篇评价，共 27 次模拟请求，原交付文件的哈希保持一致。模型用量为未知。当前生产配置的全量实验成功评价 263/263 篇，推荐 115 篇，耗时 235.944 秒。共 29 次请求，含 2 次重试，无拆批或超时，输入和输出 Token 分别为 103,258 和 20,510。与先前 40 篇实验的共同输入相比，推荐集合一致。本轮代码回归仅使用 Mock。[全量实验记录](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48249191667)

编号校验约束模型响应的结构。模型仍可能把对某篇论文的判断写到另一编号上，跨运行评分也可能变化。本阶段未测量真实模型的质量、耗时或 Token 消耗。

## GitHub Actions 手动实验

`Paper Filter Experiment` 只响应手动触发。GitHub 要求该工作流文件先存在于仓库的默认分支，届时才会在 **Actions → Paper Filter Experiment** 显示 **Run workflow**。首次合并前，PR 分支上的新增文件无法单独启用此入口。入口可用后，在 **Run workflow** 中选择受信任的代码分支。筛选器运行该分支的代码，输入由 `archive_ref` 和 `archive_date` 独立指定。

| 参数 | 默认值或可选值 |
| --- | --- |
| `model` | `qwen3.7-flash` |
| `batch_size` | `10` |
| `archive_date` | `2026-12-08` |
| `archive_ref` | 固定提交 `2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000`。也接受 `refs/heads/分支名` 或 `refs/tags/标签名` |
| `paper_limit` | `40`。填 `all` 使用全部候选 |
| `temperature` | 留空使用提供方默认值 |
| `max_api_requests` | 留空由 CLI 按正常分批数计算 |
| `max_runtime_seconds` | 留空使用自动预算，实验工作流最多 3000 秒 |
| `enable_thinking` | `default`，也可选 `true` 或 `false` |
| `thinking_budget` | 留空使用提供方默认值。关闭思考时须留空 |
| `request_timeout_seconds` | `90` 秒，可设置为正数 |

工作流使用已有 `DASHSCOPE_API_KEY`，手动运行会产生模型费用。若比较批大小 40 和 10，请保持归档日期、归档提交和论文上限一致。运行页面的 **Summary** 展示思考配置、请求超时、完整评分分布、失败原因汇总和用量统计，**Artifacts** 提供完整评分 JSON，保留 14 天。若部分论文失败，运行会保留失败状态，已生成的 JSON 仍可下载。若运行在 JSON 写入前停止，则没有可上传的评分文件。

工作流只读检出仓库，直接从 Git 提取归档，在 runner 临时目录写入实验结果。正式日报工作流、arXiv 采集、交付状态、飞书和网页发布都不参与实验运行。

## v3.0 多维摘要筛选实验

`--strategy v3.0` 使用 [完整 v3.0 Prompt](../prompts/paper-filter-v3.0.3.md)。默认策略为 `v2.1`，沿用原有单分制和 JSON 结构。两种策略共用标题和完整摘要输入、候选顺序、请求预算、重试和拆批机制。

v3.0 从标题和摘要提取主题及作者声称的贡献，分别记录 0–5 的科研相关性和技术启发性，并保存硬性排除与不确定性。Python 按以下优先级分类。

| 优先级 | 条件 | 类别 | 决策 |
| --- | --- | --- | --- |
| 1 | 硬性排除 | D | `hard_excluded` |
| 2 | 相关性至少 4 | A | `core_relevant` |
| 3 | 技术启发性至少 4 | B | `technical_inspiration` |
| 4 | 任一维度至少 3，或存在不确定性 | C | `general_or_uncertain` |
| 5 | 其余论文 | D | `low_priority` |

A、B 类推荐，仍保留原有不确定性标记。D 类区分硬性排除和低优先级。运行失败的论文保留失败原因，分类和评分分布仅统计完成评价的记录。硬性排除论文可返回合法整数或 `null`，归档时两项分数统一为 `null`，因此也不计入评分分布。对未排除论文，明确的空值占位符会归一为空，实质排除理由会触发校验失败。旧版推荐阈值只参与 v2.1 的评分和推荐。

### 对照实验参数

在 **Paper Filter Experiment → Run workflow** 中选择 `v3.0`。先设置 `paper_limit=40`，验证后再设置 `paper_limit=all`，使用全部 263 篇。以相同设置选择 `v2.1` 可获得对照组。

| 参数 | 固定值 |
| --- | --- |
| `archive_date` | `2026-12-08` |
| `archive_ref` | `2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000` |
| `model` | `qwen3.7-flash` |
| `batch_size` | `10` |
| `enable_thinking` | `false` |
| `temperature`、`thinking_budget` | 留空 |
| `request_timeout_seconds` | `90` |

Summary 会按策略显示单分制或双维评分分布。完整 `result.json` 继续作为 Artifact 保存。v3.0 额外记录 `strategy`、每篇论文的完整评价与决策、`category_counts`、`relevance_distribution`、`inspiration_distribution` 及排除、低优先级和不确定标记的数量。本轮仅使用 Mock 验证。

历史实验可对照 [v3.0.1 Prompt](../prompts/paper-filter-v3.0.1.md)。运行统计中的 `normalizations` 分字段记录归一化次数，`normalized_papers` 记录受影响的成功评价数量。单次运行最多保存 20 条 `validation_diagnostics`，内容包括请求、批次、字段、类型及必要的安全值。自由文本只记录长度，完整模型响应不存档。

### v3.0 辅助字段警告

编号、评分、排除、不确定标记及其理由按核心规则校验。辅助字段 `title_zh`、`topic` 和 `contribution` 可省略。缺失、空值、类型错误和空字符串统一归档为 `null`。中文标题及贡献描述还需含中文字符。原始英文标题仍保存在 `title` 中。

仅预期辅助字段降级时才记录警告。每条成功评价都有 `field_warnings`。没有警告时使用空数组。警告原因使用 `missing`、`null_value`、`invalid_type`、`empty_string` 或 `no_chinese_characters`，例如 `{"field":"title_zh","reason":"no_chinese_characters"}`。警告仅记录字段与原因，不影响分类、推荐或成功状态。

`stats.auxiliary_field_warnings` 按字段统计最终成功记录中的警告，`stats.papers_with_field_warnings` 统计受影响的论文数。中间失败响应的辅助字段问题不计入统计。Actions Summary 展示同样的计数。

此前 v3.0.2 人工全量实验选择 `feat/filter-strategy-v3` 和 `v3.0`，按上表指定固定归档与模型，另外设置 `paper_limit=all`、`max_api_requests=60` 和 `max_runtime_seconds=900`。

### v3.0.3 分级输出与覆盖率

当前 v3.0 策略使用 [v3.0.3 Prompt](../prompts/paper-filter-v3.0.3.md)。[v3.0.2](../prompts/paper-filter-v3.0.2.md) 和 [v3.0.1](../prompts/paper-filter-v3.0.1.md) 保留用于对照。科研兴趣、排除规则、评分语义、分类和不确定性判断沿用 v3.0.2。

| 类别 | 预期辅助字段 | 文本生成目标 |
| --- | --- | --- |
| A、B | `title_zh`、`topic`、`contribution` | 贡献约 50–80 字。启发性至少 4 时，启发理由约 60–100 字 |
| C | `contribution` | 一句约 20–40 字 |
| D，低优先级 | 无 | 省略辅助字段 |
| D，硬性排除 | 无 | 排除理由约 20–40 字 |

字数只用于指导模型写作。核心理由和评分仍按现有规则校验。Python 先分类，再按类别计算预期辅助字段。非预期字段省略、为空或无效时归档为 `null`，无警告。模型额外返回的有效辅助内容仍保留。覆盖率只计预期字段，且 `expected = available + missing`。

下一次人工对照使用 `feat/filter-strategy-v3` 和 `v3.0`，沿用上表的固定日期、归档版本、模型和推理配置，设 `paper_limit=40`、`max_api_requests=12`、`max_runtime_seconds=180`。本轮的 Mock 结果用于验证结构和请求次数，真实 Token 消耗与判断质量待人工实验。

### 实验批次并发

CLI 的 `--max-workers` 和手动实验的 `max_workers` 接受 1–10 的整数，默认 1。保持原候选顺序和批次划分，按初始批次滚动调度线程。每个初始批次内的重试与递归拆批仍串行。主线程按输入位置归并，结果和拆批路径的归档顺序与串行一致。空输入或单个初始批次无需线程池。

全局锁一次性检查请求额度和剩余时间，分配唯一请求编号并登记在途状态，网络请求在锁外进行。重试退避后重新检查两个预算。每次调用的超时取配置上限和剩余全局时间两者中的较小值。预算耗尽后，未执行批次记录失败原因，已开始的调用允许结束。HTTP 分阶段超时、在途调用和归档开销可使墙钟时间超过预算。

工作线程共用准备好的固定密钥同步 OpenAI 客户端，SDK 自动重试保持为 0。验证环境使用 OpenAI SDK 3.66.0 的 HTTPX2 2.18.1 客户端，其 `Client` 文档明确允许线程共享。工作线程共享连接池，运行期间不修改客户端配置或关闭客户端。[OpenAI SDK 客户端](https://github.com/openai/openai-python/blob/main/src/openai/_client.py) · [HTTPX2](https://github.com/pydantic/httpx2)

v3.0 和启用并发的 v2.1 记录 `max_workers`、`effective_workers`（配置值与初始批次数的较小值）及 `peak_in_flight_requests`（实际观测峰值），并按请求编号记录批次、尝试序号、SDK 调用耗时和结果。默认串行 v2.1 的 JSON 字段保持兼容。实验 Summary 展示并发数、请求、重试、拆批、耗时和 Token 统计。限流与超时仍按原策略有限重试。托管 GitHub 支持最多 25 个派发输入，当前工作流有 13 个。[GitHub 输入限制](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onworkflow_dispatchinputs)

人工对照实验 H1 复用 G2 的固定 263 篇和其他参数，只把 `max_workers` 改为 3。H1 稳定后再决定是否运行 5 Worker 对照。[G2 串行实验](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48311661582)

### v3.0 动态预算与全局停止

正常请求数为 `ceil(候选数 / 批大小)`。预计轮数为正常请求数除以有效 Worker 数后向上取整，空输入按零轮处理。v3.0 自动时间预算为 `120 + max(90, 单请求超时秒数) × 预计轮数`。默认单请求超时下，263 篇、每批 10 篇采用 1、3、5 个 Worker 时，分别为 2550、930、660 秒。显式 `max_runtime_seconds` 优先。请求额度公式和 v2.1 时间预算沿用原规则。

手动实验工作流外层 Job 上限 60 分钟，模型筛选步骤上限 55 分钟。内部预算超过 3000 秒会在模型请求前报错，可增加 Worker 数或指定较短预算。独立 CLI 不受 Actions 专用上限约束。

v3.0 收到结构化 HTTP 401/403，或连续 API 调用失败达到 `max(5, 2 × 有效 Worker 数)`，会锁定全局停止。API 返回响应即清零连续失败计数，即使后续内容校验失败。停止后不再派发请求，已在途调用仍可结束并保留成功结果。失败论文保留原因，无分类或虚构评分。Summary 和 JSON 记录预算模式、轮数、失败峰值及停止原因。强制终止 Runner 或进程仍可能导致未落盘结果丢失。
