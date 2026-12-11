# 论文优先级与补充审阅

`paper_priority` 读取已归档的 v3.0.3 筛选结果和 `rolling-paper-signals-v1` 状态，输出独立的 `paper-priority-v1` JSON。运行只读本地文件。H2、S4-B 的实际结果见[固定离线对照报告](paper-priority-experiment.md)。

## 接口

```bash
python -m paper_priority \
  --filter /tmp/paper-filter-ratings-48316615906-1.zip \
  --filter-sha256 c0f7ed5ada03360234bc94523dc90a778a77f6032f0d74bbe1de86179f60923d \
  --signals /tmp/paper-signals-state-48494535804-1.zip \
  --signals-sha256 4c5d76f42c9c049ac26de435fc18ffebd58573ceeaffe09830338814642de381 \
  --evaluation-at 2026-12-10T07:19:18.385849+00:00 \
  --output /tmp/priority-h2-s4b.json
```

筛选输入可为原始 `result.json` 或仅含该文件的 ZIP。滚动输入可为原始 ZIP，或含 `state.json`、`refresh_summary.json` 和 `manifest.json` 的已解压目录。ZIP 的可选 SHA-256 参数校验原始压缩包，滚动输入始终校验 manifest、文件哈希、run ID、筛选版本及滚动输入溯源。输出必须是新文件，且须位于滚动输入目录和生产数据目录之外。同一输入、评估时间和配置产生字节一致的结果。

程序按基础 arXiv ID 匹配，逐项核对标题和摘要哈希。缺失信号、哈希未知或内容不一致的有效筛选论文仍按 R/T 排序，外部证据不进入本版优先级。重复基础 ID 标为冲突，不替用户选择一条筛选结果。缺失、失败和非法筛选记录单独保留，已有历史状态而无筛选结果的论文只列入诊断。原始筛选记录（含理由）保存在 `paper_priorities[].screening`。

## 排序与阈值

A 类按 `(R, T, attention_level, resource_level)`，B 类按 `(T, R, attention_level, resource_level)` 字典序降序。最后按筛选输入下标和基础 ID 升序。队列完整保留 A/B。报告中的 Top-K 只用于对照。C 和 D-low 在关注度为 2 时进入补充审阅，内部按关注度、`max(R,T)`、R、T、实现候选状态排序。D-hard 的关注度达到 2 时单列审计，R/T 保持空值，原排除理由继续保留。审计同分时使用实现候选和输入顺序。所有分类和推荐标记沿用原筛选结果。

| 信号 | Level 1 默认 | Level 2 默认 | CLI 配置 |
| --- | --- | --- | --- |
| HF Upvotes | ≥1 | ≥5 | `--hf-positive`、`--hf-strong` |
| alphaXiv | 有效匹配成员 | 可比较的返回位置 ≤50 | `--alphaxiv-top` |
| Radar | 当前 Curated | 当前 Picks，或当前 Curated 且 Rating ≥1 | `--radar-rating-strong` |
| GitHub Stars | ≥1 | ≥10 | `--github-positive`、`--github-strong` |
| 7 天 Stars 增量 | ≥1 | ≥10 | `--stars-delta-positive`、`--stars-delta-strong` |
| 7 天 Upvotes 增量 | ≥1 | ≥5 | `--upvotes-delta-positive`、`--upvotes-delta-strong` |

关注度取各来源的最高等级。原始计数和 rank 分别保留，零值仍是有效观测。每个观察依据字段真实时间和显式 `evaluation_at`，由 `--freshness-hours` 控制有效期，默认 48 小时。当前滚动轮次开始前的有效字段标为 `carried_forward`。过期、未确认和明确未发现分别使用 `stale`、`unknown` 和 `not_found`。数据晚于评估时点不可用。可用的过期原值仍保留在 JSON 中。 固定实验以 S4-B 的 `finished_at` 评估。

alphaXiv 使用正向成员观测与同一观测时刻记录的原始列表位置。强信号还要求范围和位置标记可比。部分响应中的精确匹配只要成员观测仍有效即可提供 Level 1。此前的 `last_valid_rank` 不代作当前值。Radar 的历史收录记录不会触发当前关注度。增长调用 C5-C 的 `heat_delta`，使用当前观测与至少 7 个整日以前的最近有效样本，记录实际 `span_days`。样本不足时增量为 `null`。

GitHub 仓库需具备稳定 ID、`verified/paper_implementation_candidate` 关联、在有效期内的可访问状态和 Stars 观测。有效零 Stars 可满足资源门槛。相同稳定 ID 只保留最新符合条件的记录，Stars 与增量分别取最高值并保留提供该值的仓库。待核关联、第三方、依赖和未知关联均不会加分。满足门槛时 `resource_level=1`。项目页、模型和数据集保留候选证据，不加资源分数。可访问实现候选只说明该时点有可访问的相关仓库，官方身份、可运行性和复现有效性仍需核验。

## 输出解读

- `ranking_config`、`evaluation_at` 和 `input_provenance` 保存参数及两个输入的 SHA-256 和运行信息。
- `matching_diagnostics` 汇总匹配、版本不一致、哈希缺失、重复、筛选状态和无筛选的历史 ID。
- `paper_priorities` 按筛选输入顺序保存每篇的原始评估、信号值、来源、时间、有效性、触发原因、仓库排除原因、资源列表、事件、排序键和原因。四个队列按 `id` 引用这些记录。
- `attention_and_resource_updates` 分开列出强关注信号、alphaXiv 成员、HF 高票、有效 GitHub 高 Stars、可计算增量和本轮资源事件。硬排除记录可从审计队列查看。资源发现事件表示本系统首次发现，保留 C5-C 的 `initial_observation`，并区分是否发生在首次滚动刷新。项目页等候选链接同样作为证据归档。
- `experiment_summary` 包含完整的 A/B P1–P3 排序、A Top 10/20/30 和重叠率、逐 R/T 组顺序、名次变化、Provider 覆盖、高 Stars 排除样例以及单变量阈值敏感性。敏感性列出默认阈值的增减候选 ID，供人工比较。

该输入是最新状态快照，缺少被覆盖字段时无法重建完整的历史时点评分。48 小时窗口只表示现有观测仍可用。H2 只覆盖 263 篇，无法判断 S4-B 其余历史论文的科研分类。真实 S4-A/B 不足 7 天，增长仅在 Mock 中验证过正向计算。对照展示的是排序规则作用，无法由此判断科研价值提升或选出最优阈值。
