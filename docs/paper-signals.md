# C5-A 论文外部信号实验

`paper_signals` 读取既有 arXiv 归档，复用筛选器的候选排序和版本选择，生成独立 `signals.json`。每篇候选保留一条记录和用于比对的原始 ID、标题哈希、摘要哈希。模块按 arXiv ID 关联来源，GitHub 查询在其他来源收集链接后执行。外部候选只保存在输出的增量列表。

    python -m paper_signals --input data/arxiv/2026-12-08.json --output /tmp/signals.json

默认处理全部候选。使用 `--limit` 缩小样本，或用 `--providers arxiv github` 选择来源。输出必须是新文件，在同目录完成写入后原子发布。CLI 对 `no_valid_results` 返回非零退出码，结果 JSON 仍可用于诊断。

## 数据源与验证

| Provider | 入口与处理 | 校验依据 |
| --- | --- | --- |
| arXiv | `export.arxiv.org/api/query`，保留 Atom 的 `arxiv:comment` 和 `arxiv:journal_ref` 文本。历史归档按最多 50 个 ID 补充，已知版本用带版本 ID，记录归档版本和返回版本。 | 真实 Atom 返回了 `2612.11656v1` 的项目主页 Comment，本次样本未返回 Journal Ref。Journal Ref 与版本差异有离线测试。 |
| Hugging Face | 先查 `/api/daily_papers?date=…&limit=100&p=…`，再对未匹配 ID 查 `/api/papers/{id}`。最多查每个 UTC 日期五页，空页结束分页。短页继续查询，重复页、请求失败和页数上限标记为覆盖不完整。支持顶层或嵌套 `paper` 的 `id`、`upvotes`、`publishedAt`、`githubRepo`、`projectPage`，以及 `linkedModels`、`linkedDatasets` 对象中的资源 ID。 | 根据官方 SDK 和参考仓库源码核对。当前环境未取得实时响应，字段兼容性由 Mock 验证。 |
| GitHub | `GET /repos/{owner}/{repo}` 与 `GET /repos/{owner}/{repo}/readme`。读取仓库整数 ID、名字和 URL、描述、Stars、Forks、时间字段、归档及 Fork 标记、语言和许可证。README 使用 JSON 中的 Base64 文本。 | 公共匿名 REST 返回 200，实际 CLI 验证了真实零 Stars 仓库和可访问 README。Actions 自带令牌访问其他公共仓库的权限留待 S1 验证。 |
| alphaXiv | Streamable HTTP `https://api.alphaxiv.org/mcp/v1`。协商协议并回传会话头，接受 JSON 和 SSE。先确认工具存在，再仅调用 `get_hot_feed`，`limit=200`。 | Mock 验证了握手、SSE、201 条返回、重复和混合条目。当前环境未取得官方 MCP 实时响应。 |
| Radar | 从 `embodied-ai-radar.com` 读取 `curated.json` 和 `picks.xml`，兼容旧 GitHub Pages 域名及两站间的匿名跳转。Picks 按可信域名和路径解析，非 arXiv slug 仅用 curated 中的唯一映射关联。未解析条目有独立计数，非空榜单全未解析时输出明确诊断。Atom 的 `updated` 对该导出表示新增日期。 | 在 Radar 源码中核实了导出文件名、路径、字段和数据许可。Pages 实时响应受网络限制。 |

公开验证使用固定归档的两篇子样本，共发起三次匿名 HTTP 请求。`2612.11656` 的 Comment 补出了项目主页，`2612.11546` 的摘要链接对应真实零 Stars 和可访问 README 的 GitHub 仓库。另核对了 Radar 公共 GitHub REST 响应中的整数 `id`、`stargazers_count`、`full_name` 字符串和许可证对象，以及 README 的 `encoding`、`content` 字符串。HF、Radar 新旧站点的两种导出、alphaXiv 文档页和 MCP Endpoint 的出站 CONNECT 均收到代理 403。Radar 的当前域名和导出路径已由最新构建源码核实，实时响应及旧站跳转由 Mock 验证。真实覆盖率留待 S1 测量。

[arXiv API](https://info.arxiv.org/help/api/user-manual.html) · [Hugging Face SDK](https://github.com/huggingface/huggingface_hub/blob/main/src/huggingface_hub/hf_api.py) · [GitHub REST](https://docs.github.com/en/rest/repos/repos) · [GitHub README API](https://docs.github.com/en/rest/repos/contents#get-a-repository-readme) · [Radar 导出源码](https://github.com/hu-zlatan/embodied-ai-radar/blob/main/scripts/build_site.py) · [alphaXiv 官方 MCP 说明](https://www.alphaxiv.org/docs/mcp)

参考了 daily-hf-report 的分页与错误处理，以及 Radar 的 Comment、HF 元数据、仓库统计和精选实现。运行时独立于参考仓库。Radar 数据归属为 **Embodied AI Radar (https://github.com/hu-zlatan/embodied-ai-radar), CC BY 4.0**。本项目提取并转换来源字段，在归档中保留归属声明。[许可条款](https://github.com/hu-zlatan/embodied-ai-radar/blob/main/LICENSE-DATA.md)

## 证据、状态与预算

- 新 arXiv 采集复用已有 Atom 请求。历史补充仅进入信号结果。作者会议接收声明须有明确接受措辞和匹配的会议名，标为 `author_reported`。Workshop、投稿和审稿中不会认定为主会接收。
- GitHub 只查询观测到的仓库链接。规范化 `owner/repo` 并用稳定仓库 ID 归并别名。README 仅引用 ID 或标题时保留 `unverified` 与证据。同一行同时出现明确实现声明和精确论文匹配时，记录 `verified` 候选关系。模板、合集和依赖特征可能给出 `rejected`。这些信号不确认官方身份。
- 同一轮共享仓库元数据和 README，每篇论文分别评估关联证据。未知别名需要先查询或重定向才能发现稳定 ID。Stars 不相加，也不从 HF 或 Radar 缓存补作当前 GitHub 值。
- `0` 表示来源报告的零值，`null` 表示未知或不可用。HF 的 `not_in_daily_feed`、PaperInfo 404 的 `not_found`、`not_checked`、`rate_limited`、`budget_exhausted` 和 `error` 分开。GitHub 404 归为 `not_found_or_inaccessible`。alphaXiv 未上榜为 `not_in_feed`，请求失败与缺密钥使用独立状态。Radar 的布尔值在对应导出失败时为 `null`。
- 热度是本轮查询时的观察。alphaXiv Rank 为榜单展示位置，Likes、Views、Comments 保留 `null`。各来源候选之外的有效 ID 单独统计交集。覆盖期、领域和公告日期不同，这些增量不用于计算漏采或召回率。
- 默认全局预算 1000 次 HTTP、900 秒、单次超时 15 秒、HF 最多 5 Worker。各来源请求上限为 arXiv 每 50 候选 3 次、HF 350、GitHub 250、alphaXiv 10、Radar 10。HF 的 300 是最多启动逐篇查询的候选数。HTTP 上限包含初次请求、重试、重定向、分页和协议初始化。重试统计单独计显式重试启动。arXiv 串行且请求起始间隔 3 秒。GET 遇瞬时错误最多额外重试两次，404 直接返回，MCP POST 不自动重放。
- 429 及带限流头的 403 使用 `Retry-After` 或限流重置时间。等待超过剩余时间或 30 秒时，停止这批受限请求，其余来源继续。GitHub 支持权限不足时有界回退匿名查询。认证限定可信域名，关闭跨域重定向，限制响应体。凭据式 URL 查询参数、配置令牌及常见凭证模式会脱敏。
- 401 和非限流 403 只停止该查询路径及认证方式。每个 Provider 共用连续故障计数，连接错误、超时或 HTTP 5xx 连续到 5 次后停止。404 是有效响应并重置计数，429 沿用适用的重试和等待规则。已取得的结果继续存档。Summary 中的 `unfinished_queries` 统计未完成的 HTTP 逻辑查询（含被拦截的调用），HF 另记录未获得最终 PaperInfo 状态的候选数。
- 本轮只提取明确提供的链接。模型权重、数据集是否能下载仍未知。同步 HTTP 分阶段超时和归档可产生额外墙钟开销。C5-B 项目主页反查和 C5-C 历史滚动刷新留待后续。

## 输出与 S1

下例为结构片段，可访问且零 Stars 与未知 Upvotes 同时存在。

    {
      "schema_version": "paper-signals-v1",
      "papers": [{
        "id": "2612.10001",
        "huggingface": {"paper_status": "not_found", "upvotes": null},
        "github": {"repository_candidates": [{
          "repository_key": "org/repo",
          "association_status": "unverified",
          "role": "paper_related"
        }]}
      }],
      "repositories": {"org/repo": {"status": "accessible", "stars": 0}}
    }

本地 Mock 工作流 Summary 示例：

| Provider | 状态 | HTTP 请求 |
| --- | --- | ---: |
| arXiv | success | 6 |
| Hugging Face | success | 270 |
| alphaXiv | skipped_missing_credentials | 0 |
| Radar | success | 2 |
| GitHub | success | 11 |

该 Mock 产出 263 条记录、289 次请求。38 篇有观测信号或原始资源链接，225 篇无观测且查询不完整。这些数字仅用于验证归档和统计路径。另有 Mock 覆盖 HF 故障降级、真实零值语义、跨来源精确匹配及有认证的 MCP 握手。

人工审核后，在 Actions 选择 **Paper Signals Experiment**，使用以下默认参数运行 S1。GitHub 要求新增工作流先存在于默认分支，才显示首次手动运行入口。如需启用 alphaXiv，在其网页账户的 API Key 设置生成密钥，并存为仓库 Actions Secret `ALPHAXIV_API_KEY`。其余来源可独立运行。[alphaXiv 官方设置说明](https://www.alphaxiv.org/docs/mcp)

| 输入 | S1 值 |
| --- | --- |
| `archive_date` | `2026-12-08` |
| `archive_ref` | `2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000` |
| `paper_limit` | `all` |
| `hf_lookback_days` / `hf_max_paper_requests` | `7` / `300` |
| `max_requests` / `max_runtime_seconds` / `request_timeout_seconds` | `1000` / `900` / `15` |
| `max_workers` | `5` |
| `providers` | `arxiv huggingface alphaxiv radar github` |

结果通过 Actions Summary 和 `signals.json` Artifact 提供。工作流只读，实验无需 DashScope Secret。
