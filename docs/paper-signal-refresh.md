# 历史论文外部信号刷新

**Paper Signals Refresh Experiment** 读取指定提交的 arXiv 归档，并将本轮观察合并到上一轮显式选定的状态。首次运行可以无状态开始。实验工作流仅手动触发，使用 `contents: read` 与 `actions: read`。生产日报、LLM 筛选、推送和归档写入均独立于此实验。

## 论文范围与 Provider 刷新

截至 `as_of_date` 读取输入目录中所有日期文件，默认按最早已知的合格公告日期保留最近 30 个日历日的论文，包含截止日。准入、版本选择和顺序复用 arXiv 采集器的合格公告规则。Cross-list 和 replacement 不重置论文年龄。未曾合格的 replacement 不创建追踪对象，已追踪的论文退出窗口后仍保留。状态保存 `first_eligible_date`（首次合格公告时间的已知上界）、`first_eligible_date_lower_bound`（归档无法证明时为 `null`）、最近合格公告及任意类型公告日期、选中归档版本、归档中最高版本和 arXiv API 最近观测版本。归档清单逐文件保存 SHA-256，并列出活跃窗口中没有文件的日期，其中可能包含无公告日。

| 来源 | 调度与观测规则 |
| --- | --- |
| Hugging Face | 每轮按执行时的 UTC 日期查询最近 21 天 Daily Papers，每日一次有界分页。按 ID 匹配，保留各收录日期与观察时间。Daily Papers 和 PaperInfo 的有效值按实际 `collected_at` 合并，每个 UTC 日期保留最新快照，事件使用本轮最终有效值。未匹配、分页不完整、有效零值是不同状态。PaperInfo 只检查尚未完成初查、到期重试，或有新项目链接/新 arXiv 版本且还缺模型与数据线索的论文。逐篇上限 300。 |
| alphaXiv | 每轮一次 Hot Feed。分别记录 API 返回完整性、身份解析完整性，以及匹配论文的位置是否有效。精确匹配保留原始返回列表的从 1 开始的位置，包括夹有未知身份的返回。只有范围相同且前后位置都可比较时才记录 Rank 变化。明确部分返回或含重复 ID 的列表仍保留原始位置，停止 Rank 变化比较。身份未解析或查询失败时，未匹配论文保持此前成员状态。Rank 的范围是返回列表。 |
| Embodied AI Radar | 每轮获取一次 Curated 和 Recent Picks，分别更新状态和观察时间。保留历史精选、已知 Rating 和资源。Picks 消失仅更新当前成员状态。 |
| arXiv | 初次检查使用 C5-A 的归档元数据补充规则。历次对象默认每 7 天以基础 ID 查询最新版本。新链接在同轮进入项目页和 GitHub 查询。 |
| Project Page | 新候选首次检查，缺少有效实现候选的到期复查，新增证据可重新检查。共享规范化地址及一次 HTML 访问，关联按论文保存。沿用 C5-B 的匿名 HTTPS、固定公网 IP、实际对端和 TLS 校验，以及每跳、响应体限制。 |
| GitHub | 已知可访问仓库默认每个 UTC 日期最多刷新一次元数据，404 或失败默认 7 天复查。以稳定仓库 ID 共享热度与归并已知别名，README 证据按论文保存。首次、恢复访问或有推送/论文证据变化且到期时查询 README。若新关联证据受间隔、预算或不可访问限制，论文关联进入 `pending_revalidation`，保留 `last_valid_association`、`pending_evidence` 和未复查原因。模型与数据资源的公开、可下载状态仍未知。 |

先获取三个全局榜单来源，再执行 arXiv、PaperInfo、项目页和 GitHub。待查询对象按新发现和已到期对象交错，历史任务按最早的尝试或观测时间排序。交错起点跨轮轮换，允许预算仅够一项时仍给历史任务机会。请求限制按来源及全局同时计算，显式重试、分页、重定向和 MCP 协议均计入。已知别名只查询一次。首次遇到两个尚未识别为同一仓库的 URL 时，可能需要分别解析身份。

默认全局预算为 1000 次请求、900 秒、单次请求 15 秒、5 Worker。Provider 请求上限沿用 C5-A/B。CLI 可独立配置 `--github-repository-limit`（默认 200）、`--github-readme-limit`（50）、`--hf-paper-limit`（300）、`--project-page-limit`（100）、`--github-refresh-days`（1）、`--resource-recheck-days`（7）和 `--heat-delta-days`（7）。这些对象上限与 HTTP 请求上限同时生效。Actions 将内部时间预算限制为 1200 秒、单次请求限制为 60 秒，刷新步骤上限 24 分钟，Job 上限 30 分钟。

## 状态和事件

每轮生成一个新目录。

| 文件 | 内容 |
| --- | --- |
| `state.json` | 论文、仓库、别名、来源证据、Provider 最新值和尝试、按日期的热度、事件、运行与输入校验信息 |
| `refresh_summary.json` | 论文输入范围、有序 ID 及内容哈希、Provider 检查和预算计数、逐对象任务状态、资源、热度和事件统计 |
| `manifest.json` | Schema、运行标识、状态和 Summary 的 SHA-256，用于恢复时验证完整性 |

每个来源单独保留 `last_attempt_at`、`last_attempt_status`、`last_successful_observation_at`、`last_known_value` 和字段级观测时间。HF 的榜单成员状态与论文元数据分开，Radar 的两个导出字段分别记时。失败、未查和未知字段保留旧值，不产生新热度。真正的零值可替换此前的非零值。较旧的响应不能覆盖较新字段。共享资源合并重复证据，保留不同来源及互相冲突的角色。事件保留来源、前后值、观察时间、run ID、事件 ID 与相关证据。首次发现和第一次有效观测通过 `initial_observation` 标明，初始 Stars 和 Upvotes 不记为增长。重放同一个 run ID 不发请求，也不重复生成状态变化。

热度默认保留最近 45 个 UTC 日期，每个实体每天保存最新有效样本。Stars 和 Upvotes 用当前最近有效观测减去至少 7 个整日以前的最近有效样本。允许负值，无基线时增量为 `null`。最新值超过 7 天标为 `stale`，即使最近样本超出历史保留窗口，最后有效值仍在状态中。榜单未匹配不会生成数值快照。

两轮固定 263 篇 Mock 生成的 `state.json` 节选。时间和数值均来自 Mock。

```json
{
  "schema_version": "rolling-paper-signals-v1",
  "last_run_id": "mock-2",
  "repositories": {
    "github:1": {
      "key": "refresh/shared",
      "repository_id": 1,
      "stars_change": {
        "current_value": 17,
        "previous_value": 9,
        "delta": 8,
        "current_observed_at": "2026-12-18T12:00:00.000000+00:00",
        "previous_observed_at": "2026-12-10T12:00:00.000000+00:00",
        "span_days": 8.0,
        "stale": false
      }
    }
  },
  "events": [{
    "event_type": "hf_upvotes_changed",
    "previous": 8,
    "current": 14,
    "source": "huggingface",
    "observed_at": "2026-12-18T12:00:00.000000+00:00",
    "run_id": "mock-2",
    "initial_observation": false,
    "paper_id": "2612.11710",
    "event_id": "dece314314412a7c1e44a63c6b302ff6c1556aac7efaab3490180e61de7858f9"
  }]
}
```

| 固定 263 篇离线 Mock | 第一轮 | 第二轮 |
| --- | ---: | ---: |
| 活跃论文 | 263 | 263 |
| 模拟 HTTP 请求 | 332 | 72 |
| 重试 | 0 | 4 |
| 项目页首次／复查 | 21／0 | 0／20 |
| 仓库元数据／README 查询 | 13／1 | 13／1 |
| 有效 Stars／Upvotes 观测 | 1／2 | 2／1 |
| alphaXiv 当轮有效位置 | 2 | 2 |
| 可计算 Stars／Upvotes 增量 | 0／0 | 1／1 |

两轮将 Stars 从 9 更新到 17、Upvotes 从 8 更新到 14，相隔 8 天。第二轮模拟 Radar Picks 和 HF 历史分页失败，保留已知值并确认失败论文未生成新的 Upvotes 快照。两轮都有未知身份的 alphaXiv 条目，精确匹配位置仍保存，未匹配的历史成员未产生退出事件。还模拟了 404 仓库恢复访问、数据集发现和项目页跳过。两轮的有序输入 ID 和标题、摘要的 SHA-256 一致。固定 Mock 只装载 12 月 8 日单日文件，以复现 263 篇基线。工作流默认的三份日期文件在本地 Mock 中生成 477 篇活跃记录并验证 Summary。

## 人工运行 S4

工作流文件先要出现在默认分支，GitHub 才会首次提供手动入口。审核通过后，选择 **Paper Signals Refresh Experiment**，在每一轮使用相同代码分支与提交，并核对 Summary Artifact 中的 `code_sha`。

1. **S4-A** 使用 `archive_ref=2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000`、`as_of_date=2026-12-08`、30 日活跃窗口、21 日 HF 窗口、45 日热度历史、7 日资源复查，Provider 设为 `arxiv huggingface alphaxiv radar project_page github`。保留默认请求预算，`previous_run_id` 留空。alphaXiv 复用已有 `ALPHAXIV_API_KEY`，缺少凭据时明确跳过。
2. **S4-B** 保持同一组参数，将 `previous_run_id` 填为 S4-A 的数字 Actions Run ID。对照实际请求、资源复查与状态变更。
3. **S4-C** 在存在相隔至少 7 天的真实观测后，使用同样参数并指定上一轮 ID。检查增量、基线时间和 stale 标记。改动 `as_of_date` 只移动论文窗口，不会改变观察时间。

恢复只接受同仓库本工作流已完成手动运行的最后一次尝试 Artifact，并验证 ZIP 文件清单、各文件校验和、Schema、运行 ID 和代码 SHA。Artifact 过期、错误来源、校验失败或下载失败会终止恢复。若托管环境阻止跨运行下载，可手动下载并解压明确选定的 Artifact，再向 CLI 传入其中的 `state.json`。直接 CLI 按 JSON Schema 校验本地输入，并记录其文件哈希。

```bash
python scripts/signals_refresh_inputs.py \
  --archive-ref 2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000 \
  --archive-dir /tmp/refresh-archive --previous-dir /tmp/unused \
  --repository RedBeanCake/daily-robot-report
python -m paper_signal_refresh \
  --archive-dir /tmp/refresh-archive --as-of-date 2026-12-08 \
  --archive-ref 2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000 \
  --code-sha "$(git rev-parse HEAD)" \
  --previous-state /tmp/explicit-previous/state.json \
  --previous-state-source manually-downloaded-artifact \
  --output-dir /tmp/refresh-next
```

首次 CLI 运行省略两个 previous 参数。输出目录必须不存在，并与输入归档和生产数据目录分开。

## 验证边界

跨运行 Artifact 恢复在 Mock 中验证。S1、S3 的直接下载返回 403，随后通过 GitHub 连接器取得 ZIP，离线验证了两份有序输入和哈希完全一致。用当天真实观测时间回放纯合并函数，S1 有 40 个 Stars 样本和 15 个 Upvotes 样本，S3 有 62 个和 17 个。两轮相隔约 11.83 小时，可计算的 7 天增量为 0 项。S1、S3 使用不同的发现逻辑，资源差异无法证明实际发布时间。这次回放没有生成可作为 S4 前序输入的状态。[S1](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48328658333) · [S3](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48458233148)

将 S1 和 S3 Artifact 保存的 alphaXiv 条目通过 Mock 响应回放，S1 的 201 条有 4 条身份未解析，21 篇匹配论文全部保留原始位置。S3 的 201 条有 7 条身份未解析，16 篇匹配论文全部保留位置，5 篇未匹配的往期成员继续保留，未产生退出事件。旧 Artifact 只有条目记录，缺少原始响应的分页或截断标记，回放只验证位置及保守退出语义。

系统只给出了已知最早公告时间，归档缺口仍需外部资料确认。榜单窗口、零值和未知值应按各来源解释，候选资源链接不确认官方身份。设计只裁剪热度样本，状态、事件与运行溯源会随实验累积。恢复限制为 100 MB，当前未加入分段状态。请求预算偏小时，检查可能结转，强制终止 Runner 后也无法恢复未归档的内存结果。

参考了 Radar 的窗口、短期快照、按需复查与摘要视图。历史值仅保留在其真实观测日期。[Radar repo_stats](https://github.com/hu-zlatan/embodied-ai-radar/blob/main/scripts/repo_stats.py) · [hf_papers](https://github.com/hu-zlatan/embodied-ai-radar/blob/main/scripts/hf_papers.py) · [project_code](https://github.com/hu-zlatan/embodied-ai-radar/blob/main/scripts/project_code.py) · [make_digest](https://github.com/hu-zlatan/embodied-ai-radar/blob/main/scripts/make_digest.py) · [repo-stats workflow](https://github.com/hu-zlatan/embodied-ai-radar/blob/main/.github/workflows/repo-stats.yml)
