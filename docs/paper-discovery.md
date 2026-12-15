# Task 004-B 外部发现与统一查询

独立命令，不发布网站、不写交付记录、不运行模型。用同一个持久目录串行重复执行。
先从仓库根目录生成含历史日报报告的只读站点视图，输出目录放在站点和仓库之外。

```sh
python scripts/prepare_ohana.py /tmp/ohana-site
# 在线采集，alphaXiv 使用环境变量 ALPHAXIV_API_KEY，未配置则明确跳过
python -m paper_discovery --site /tmp/ohana-site --output /tmp/ohana-discovery --live
# 离线重放最后的观测，复用已有元数据
python -m paper_discovery --site /tmp/ohana-site --output /tmp/ohana-discovery --snapshot /tmp/ohana-discovery/snapshot.json
```

跨 Runner 需自行保留 discovery.json。snapshot.json 只有最近一次来源观测及诊断，
不含在线补查的摘要。summary.json 的 snapshot_counts 是本次各来源去重数，
external 是累计外部 ID 数，external_only 是当前站点没有的外部 ID 数，
unique 是并集。new_discoveries 含首次获得外部标记的库内论文。
检查 sources 及 metadata_error 判断部分失败，空结果不代表下榜。

## 输入与日期

- HF Daily 首次查最近七个 UTC 日期，之后至少回看三天，中断按上次分页完整日期补至最多七天。保留收录日、返回位置和票数。零票有效，缺值不清空 last_hf_votes。
- alphaXiv Hot 每次只读当前榜单，保留原位置及未解析位置。只将与 hot_snapshots 当次 collected_at 对应的观测解释为当次榜单。旧位置不是当前排名。未识别条目不猜测身份。
- [Embodied AI Radar](https://github.com/hu-zlatan/embodied-ai-radar)（CC BY 4.0）仅用 curated.json 的 added 近七日，保留 rating 和来源 URL，不抓普通 Feed。
- observed_at 为采集时间。first_discovered_at 为本模块首次观测时间，metadata.published_at 来自 arXiv 首次提交时间，均不替代平台日期。无统一热度分数。
- 先查本地公告归档，再按每批 50 个 ID 从 arXiv 补缺，间隔至少 3.1 秒。共用 100 次请求、600 秒预算。不会定期刷新没有新版本线索的旧元数据。

## 数据契约

discovery.json 使用 ohana-discovery-v1，papers 按基础 arXiv ID 存储。
sources 按来源、UTC 观测日和平台日期保留最新记录。metadata 缓存最新已知的带版本标题及完整摘要和各自 SHA-256，不复制 L2 文件。
调用 paper_discovery.unified(site, state) 逐篇得到 id、library、external，以及外部论文的 action。
外部先发现不影响随后正式 arXiv 筛选。未筛选不赋分、不生成分类。

- reuse_l2 要求 ID、版本、标题与归档摘要匹配，并检查报告文件名中的哈希。仅表示可复用该版本的现有报告，质量状态沿用原记录。
- check_version 保留原报告待核对，不自动重新分析。
- metadata_pending 等待后续在线补查。
- brief_candidate 表示可供后续简介模块处理，本阶段不生成简介。

首次接入前需确定状态的长期保存和清理方式。当前文件仅支持单写者，不自动恢复超过七天的缺口，也无法还原错过的滚动榜单。
