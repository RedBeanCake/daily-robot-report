# Task 005 开发与恢复记录

目标是让研究者从研究问题进入技术路线，再比较两篇论文，核对决策依据。分支 feat/research-insights。起点为 origin/main f12ad288b0aa03b1f14eb10d07363a63d51c8f23，工作区原检出 fe61906 已落后。仅离线构建，不改调度、模型或历史数据，不合并、不上线。

## 1 · 基线与调查

- 已读 #50 来源与观测、#54 速读、#60 PDF 回退，核对 daily.yml、部署白名单、V6.1 提示词、版本哈希、历史快照、外部投影、浏览器路由与现有测试。无仓库 AGENTS.md。用 Python 3.12、requests、bs4、openai、requirements-l2.txt，运行 `python -m unittest discover -s tests`，445 项通过。预装 venv 单独缺 jsonschema，系统 Python 单独缺 bs4，合用后正常。
- `python scripts/prepare_ohana.py <新目录>` 先构建基线。128 份旧日报、11 个主库公告日（12 月 9–23 日），去重后主库 1,382 篇，374 完整和 167 部分报告，401 份显式 ohana-v61，140 份无该标志，841 篇暂无报告。外部 1,379 个 ID，重叠 357，合计 2,404。原始 15 份公告归档 2,571 条、2,357 个 ID，不能直接作为阅读库。
- arxiv_collector 按公告和版本整合 RSS、recent、Atom。paper_library 与 library_daily 维护初筛、优先队列及 L2。正文和可复用解析缓存不在公开网页，仓库有结构化分析、部分锚点与内容寻址 Markdown。历史 editions 在 prepare_ohana 时按标题、摘要、版本、较新生产稿优先规则覆写投影。external_daily 的合并依赖 prepare()，新功能只接 CLI 站点出口，避免给外部采集的中间构建增加研究任务。
- 98 篇主库当前版本高于 v1，原公告不等于当前内容出现日。12 月 11 日 records 中 86 条 backfill_only。Hot 有 partial，HF/Radar 的归属日可早于观测。采用按公告回看当前证据、保守筛除修订和迟录的周进展，拒绝推断热度、首创或因果。
- 调研记录见 research.md。已预先独立划分 10 组参考查询，留出组与开发组不共享论文。先建立离线记忆、路线与候选，再评测、复核、改进、浏览器验证。WebKit 官方二进制域名被拒，正在验证 WebKitGTK 替代路径。

## 2 · 首版离线投影

- research_insights/memory.py 仅为当前公开行补同版本摘要、可核对时间与报告分栏。cache.py 的 SQLite 置于站点、仓库之外，分批落盘。facets.py 与 relations.py 通过场景、机制、词项倒排选候选，build.py 只按合格证据装配路线、周报和分片。scripts/prepare_ohana.py 命令行最后发布入口，prepare() 库函数不变。
- 初次运行 `python scripts/prepare_ohana.py ../v1 --require-insights --insights-cache ../scratch/v1.sqlite`。2,404 篇均有摘要，1,198 篇符合周报时间口径，16 篇版本化精读、9 组对比，4 个专题。自动评估 27,829 对，保留 489 条。研究目录约 4.6 MiB。REARVIEW 的 streaming memory 与 WRP 的未来动力学曾漏掉，已增加描述变体。原文参考判断由隔离的第二个角色预先固定，不读取算法输出。
- 待做：对冻结算法进行首次定量评估，审查误判和效率，改进增量及时间边界，在独立站点复测 Chromium 和 WebKitGTK，补回归、交付说明和 PR。

## 3 · 独立评估与修正

- 首版算法冻结于 ef04589。参考判断 sha256 2fcd385d50f908b2e60c65894a8fb641cda78d4aecad51549b0a5044f1b7c6fb。运行 `python -m research_eval.evaluate ../v1 --split dev` 与 `--split test`。开发集强关联可见数（标签、TF-IDF、首版）为 1/4/3，留出集为 0/2/4，各 5 对。留出判断已揭示，之后均为回顾性比较。
- 精读现有 21 篇、11 对照。审查发现 DirectAct “no ... teacher distillation”、memory-free 和 WAM 背景句误分，修正为原句匹配与否定排除，区分 VLA 动作支路与视觉端，显示证据原句。候选倒排改为按机制先筛与有界稀有词补充，27,829 对降为 7,813 对，单次候选计算 13.92s 降至 0.17s。v2 保留 401 条。开发/原留出强关联分别命中 4/5、5/5，但两组各 5 个中等联系均未显示，需审查多样性。
- Chromium 与 WebKitGTK 2.52 已在本机多宽度跑通。WebKit 原生 disclosure 箭头和小屏主题条已修复。下一步为时序独立性、离线缓存、站点端到端回归，以及用论文对照核对是否值得保留跨域关系。

## 4 · 证据复查、时间边界与增量实验

- 在对称上限 4 条中至多保留一个有特定双侧机制依据的迁移假设。排除了仅在背景中提到的 motion capture、把动作去噪做强化学习信用分配误作推理提速、把文字压缩当视觉令牌压缩等失败案例。支持句收紧到同一句内。最终 7,298 对主索引候选，973 对过初筛，295 条展示，涵盖 202 篇。4 个专题 16 条路线涵盖 112 篇。两组各 5 个中等关联各命中 1 个。参考集之外仍可能误判。
- 周进展只对截止时间内的初版重建候选集，额外判断也走缓存。精读之外自动补充跨期线索，保留双方逐字依据。只展示最近 2 个有足够公告日的窗口。主库、外部读者层和报告各自有版本校验。与正式站点代码相同的 prepare 命令加 --require-insights 可强制核查可选层。
- `python -m research_eval.verify ../final-site` 核查 2,404 个 ID、所有分片、双向关系、报告哈希和逐字引文，通过。`python -m research_eval.benchmark ../final-site` 冷 4.851 秒，热 0.857 秒，字节一致。抽出再放回 2612.36781v1，重新抽取 1 篇，重算 37 对，进入 3 条路线。未使用新付费 API、Token 或模型。
- 已新增 16 项单元测试和双引擎验收脚本。12 月 22 日的固定测试直接跑在 23 日快照上得到 224 篇而预期 122，切换 d112d0a 数据及新前端后通过。当前计数单独逐一检查。下一步核对最后一次回归和截图、完成成本与交付文档、推送独立 PR。
