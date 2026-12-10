# 论文外部信号实验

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
- GitHub 只查询观测到的仓库链接。规范化 `owner/repo` 并用稳定仓库 ID 归并别名。README 只有论文引用时保留 `unverified` 与引用证据。明确的实现声明、项目页代码链接和论文侧佐证按下文规则评估。
- 同一轮共享仓库元数据和 README，每篇论文分别评估关联证据。未知别名需要先查询或重定向才能发现稳定 ID。Stars 不相加，也不从 HF 或 Radar 缓存补作当前 GitHub 值。
- `0` 表示来源报告的零值，`null` 表示未知或不可用。HF 的 `not_in_daily_feed`、PaperInfo 404 的 `not_found`、`not_checked`、`rate_limited`、`budget_exhausted` 和 `error` 分开。GitHub 404 归为 `not_found_or_inaccessible`。alphaXiv 未上榜为 `not_in_feed`，请求失败与缺密钥使用独立状态。Radar 的布尔值在对应导出失败时为 `null`。
- 热度是本轮查询时的观察。alphaXiv Rank 为榜单展示位置，Likes、Views、Comments 保留 `null`。各来源候选之外的有效 ID 单独统计交集。覆盖期、领域和公告日期不同，这些增量不用于计算漏采或召回率。
- 默认全局预算 1000 次 HTTP、900 秒、单次超时 15 秒、HF 最多 5 Worker。各来源请求上限为 arXiv 每 50 候选 3 次、HF 350、GitHub 250、alphaXiv 10、Radar 10。HF 的 300 是最多启动逐篇查询的候选数。HTTP 上限包含初次请求、重试、重定向、分页和协议初始化。重试统计单独计显式重试启动。arXiv 串行且请求起始间隔 3 秒。GET 遇瞬时错误最多额外重试两次，404 直接返回，MCP POST 不自动重放。
- 429 及带限流头的 403 使用 `Retry-After` 或限流重置时间。等待超过剩余时间或 30 秒时，停止这批受限请求，其余来源继续。GitHub 支持权限不足时有界回退匿名查询。认证限定可信域名，关闭跨域重定向，限制响应体。凭据式 URL 查询参数、配置令牌及常见凭证模式会脱敏。
- 401 和非限流 403 只停止该查询路径及认证方式。每个 Provider 共用连续故障计数，连接错误、超时或 HTTP 5xx 连续到 5 次后停止。404 是有效响应并重置计数，429 沿用适用的重试和等待规则。已取得的结果继续存档。Summary 中的 `unfinished_queries` 统计未完成的 HTTP 逻辑查询（含被拦截的调用），HF 另记录未获得最终 PaperInfo 状态的候选数。
- 模型权重、数据集是否能下载仍未知。同步 HTTP 分阶段超时和归档可产生额外墙钟开销。[历史信号刷新实验](paper-signal-refresh.md)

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

## C5-B 项目主页与仓库关联

在 CLI 的 `--providers` 或 **Paper Signals Experiment** 的 `providers` 中加入 `project_page` 即可启用项目主页发现。默认仍使用 S1 的五个来源。发现步骤先合并各来源提供的项目链接，再访问单层 HTML，最后让已有 GitHub Provider 查询发现的仓库。优先访问尚无 GitHub 候选的论文项目页。候选依据和来源随页面归档。普通未知链接原样保留，保守候选包括带项目路径的论文侧 GitHub Pages 链接。

    python -m paper_signals --input data/arxiv/2026-12-08.json \
      --providers arxiv huggingface alphaxiv radar project_page github \
      --output /tmp/signals-s3.json

页面解析收集 GitHub、Hugging Face 和带资源线索的其他链接。记录链接文字、周围文本、原始 href、最终页面 URL 和论文匹配依据。相同资源合并来源证据，相同规范化项目页复用抓取结果。页面模板、无效按钮和 Coming soon 链接会过滤。

论文链接保留为 `reference`，即使链接文字包含 Model 或 Data。有明确 Hugging Face 资源路径或带资源标签的权重、数据文件链接保留相应类型。普通网页上仅凭文字识别的模型或数据链接保留 `unknown` 类型，并在证据中记录 `candidate_resource_type`。证据的 `resource_role` 区分 `paper_resource_candidate`、`base_model`、`dependency`、`reference`、`third_party` 和 `unknown`。模型和数据链接仅作为候选保存，下载可用性和公开状态仍未知。

`coverage_before`、`coverage_after`、`coverage_gain` 按论文统计原始候选覆盖，包含带可能类型的未验证链接及外部资源。独立的 `paper_resource_candidate_coverage` 只统计项目页发现、类型有依据且无外部角色冲突的目标论文资源候选。同一资源如果同时具有目标和外部角色证据，两种证据都保留，且该资源不计入目标覆盖。

启用项目页检查时，`stats.project_page_checks` 与 Summary 分别汇总 `complete`、`no_candidates` 和 `incomplete` 的论文。无候选的论文自动完成项目页检查。有候选时，每一页必须完成静态检查。成功访问但未发现目标候选记为 `no_resources`。带脚本且未提取到目标候选的页面记为 `possible_dynamic`，其检查仍不完整。请求故障、安全拒绝或预算跳过也使对应论文无法计入全局 `fully_checked`。

项目页通过独立匿名连接访问。每一跳只接受 HTTPS 443，无 URL 凭据。解析结果中只要包含非公网地址，整跳就会被拒绝。实际套接字连接至已验证的数值 IP，再核对对端地址并用目标域名校验 TLS。重定向重新验证。项目页请求不使用代理、认证会话、Cookie 或令牌。只读取 HTML 或 XHTML，不执行脚本或继续请求页面中的链接。

| 项目页限制 | 默认值 |
| --- | ---: |
| 每轮候选页 | 100 |
| 并发 | 至多 5，受全局 Worker 配置约束 |
| 每跳超时 | 至多 15 秒，受全局请求超时和剩余预算约束 |
| 响应体 | 1,500,000 字节 |
| 每页重定向 | 2 |
| 项目页 HTTP 请求 | 200，与全局预算共计 |

项目页不重试。同一域名返回限流后，跳过该域名剩余页面。DNS 查询使用系统解析器，可能独立于套接字超时返回。不同起始 URL 可能重定向到同一个最终地址，产生额外请求。访问失败时仍保存其他页面和来源的结果。

新旧仓库规则使用同一轮取得的元数据与 README。新规则可以把限定邻近文本中的实现声明与精确论文标识关联，也可以用论文侧代码声明和 README 标题相互佐证。框架、库、工具包字样不再单独导致依赖拒绝。仓库简称、Hugging Face 或 Radar 链接提供附加证据。引用、冲突与第三方复现分别留档，`official_identity` 与访问状态、论文关联状态独立。Summary 显示覆盖增量及新旧状态计数，`stats.github.association_comparison.changes` 保留逐论文证据。

以下是归档结构片段，例中的仓库由项目主页发现。

    {
      "repository_key": "org/repo",
      "association_status": "verified",
      "role": "paper_implementation_candidate",
      "association_evidence_level": "strong",
      "official_identity": "unknown",
      "legacy_association_status": "unverified",
      "evidence": [{
        "source": "project_page",
        "project_page_url": "https://robot.example/project",
        "final_page_url": "https://robot.example/project/",
        "original_href": "https://github.com/org/repo",
        "anchor_text": "Code",
        "context_excerpt": "Project resources",
        "extraction_method": "html_anchor",
        "resource_type": "github_repository",
        "collected_at": "2026-12-09T00:00:00+00:00",
        "association_status": "unverified",
        "paper_match": "citation_arxiv_id",
        "resource_role": "paper_resource_candidate",
        "association_evidence_level": "strong"
      }]
    }

### 验证与 S3

Ortho2Policy 的公开 GitHub README 返回 HTTP 200，首部包含项目名和论文副标题。arXiv 摘要与 API Comment 都指向同一个仓库。同一份 README 和仓库元数据代入两套规则，旧规则给出 `rejected/dependency`，新规则给出 `verified/paper_implementation_candidate`，官方身份为 `unknown`。[GitHub 仓库](https://github.com/genius-horse/Ortho2Policy) · [arXiv 公告](https://arxiv.org/abs/2612.10646) · [arXiv Atom](https://export.arxiv.org/api/query?id_list=2612.10646v1)

本地 Mock 复用固定归档和实验工作流的 CLI、参数校验与 Summary 步骤，产出顺序和哈希一致的 263 条记录。20 个模拟项目页均发起了请求，新增 1 个 GitHub 候选，合计 317 次模拟 HTTP 请求。当前环境对公开项目页的直接 DNS 解析未成功，实际项目页覆盖率及可访问性待 S3 记录。

人工审核后运行 S3，沿用上表的 `archive_date=2026-12-08`、`archive_ref=2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000`、`paper_limit=all` 和预算，设置 `providers=arxiv huggingface alphaxiv radar project_page github`。优先比较同一轮的前后资源覆盖及新旧关联变化，抽查 Ortho2Policy、新规则拒绝或改判的样本和新增仓库。S1 的绝对数量会随外部源变化。[S1 运行](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48328658333)
