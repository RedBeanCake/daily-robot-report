# Task 005 开发与恢复记录

目标是让研究者从研究问题进入技术路线，再比较两篇论文，核对决策依据。分支 feat/research-insights。起点为 origin/main f12ad288b0aa03b1f14eb10d07363a63d51c8f23，工作区原检出 fe61906 已落后。仅离线构建，不改调度、模型或历史数据，不合并、不上线。

## 1 · 基线与调查

- 已读 #50 来源与观测、#54 速读、#60 PDF 回退，核对 daily.yml、部署白名单、V6.1 提示词、版本哈希、历史快照、外部投影、浏览器路由与现有测试。无仓库 AGENTS.md。用 Python 3.12、requests、bs4、openai、requirements-l2.txt，运行 `python -m unittest discover -s tests`，445 项通过。预装 venv 单独缺 jsonschema，系统 Python 单独缺 bs4，合用后正常。
- `python scripts/prepare_ohana.py <新目录>` 先构建基线。128 份旧日报、11 个主库公告日（12 月 9–23 日），去重后主库 1,382 篇，374 完整和 167 部分报告，401 份显式 ohana-v61，140 份无该标志，841 篇暂无报告。外部 1,379 个 ID，重叠 357，合计 2,404。原始 15 份公告归档 2,571 条、2,357 个 ID，不能直接作为阅读库。
- arxiv_collector 按公告和版本整合 RSS、recent、Atom。paper_library 与 library_daily 维护初筛、优先队列及 L2。正文和可复用解析缓存不在公开网页，仓库有结构化分析、部分锚点与内容寻址 Markdown。历史 editions 在 prepare_ohana 时按标题、摘要、版本、较新生产稿优先规则覆写投影。external_daily 的合并依赖 prepare()，新功能只接 CLI 站点出口，避免给外部采集的中间构建增加研究任务。
- 98 篇主库当前版本高于 v1，原公告不等于当前内容出现日。12 月 11 日 records 中 86 条 backfill_only。Hot 有 partial，HF/Radar 的归属日可早于观测。采用按公告回看当前证据、保守筛除修订和迟录的周进展，拒绝推断热度、首创或因果。
- 调研记录见 research.md。已预先独立划分 10 组参考查询，留出组与开发组不共享论文。先建立离线记忆、路线与候选，再评测、复核、改进、浏览器验证。WebKit 官方二进制域名被拒，正在验证 WebKitGTK 替代路径。
