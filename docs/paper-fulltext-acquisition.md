# 全文分析调度和获取实验

本阶段从 C6 排序生成分析计划，并为后续 HTML/PDF 获取提供独立实验工具。L2/L3 仅代表计划深度。获取不运行全文解析器、OCR 或模型，也不更新正式日报。

## 调度与状态

采用 arXiv 公告日和归档新增／交叉公告判断当日队列。使用基础 ID、固定版本及标题／摘要 SHA-256 关联有效筛选。已知更早首次合格公告的重复 cross-list 归入历史，replacement-only 不直接入当日队列。最早可见公告来自可用归档和滚动状态，更早的归档缺口仍可能存在。版本只从归档、明确版本 ID 或与公告日和哈希绑定的归档元数据补足。版本无法确认时标记 `version_unresolved`。

每日 L2 默认 A 20、B 4、补充审阅 3、历史 3。原队列保持 C6 顺序，缺额按 A、B、补充审阅、历史补充。历史回看前 30 个自然日，先看有效新增信号，再按 A、B、补充审阅分组沿用各自 C6，最后按公告日和基础 ID 确定顺序。历史强增长须有有效的滚动增长依据。首次历史观测不会变成增长，模型和数据集事件仅表示新发现候选。未筛选的历史论文无自动名额。

L3 默认选 A 4、B 1，优先当日论文，从当前 L2 或已成功完成 L2 的同版本对象升级。B 不足可用 A 补足。补充审阅对象默认只规划 L2。人工选择可传 `--manual`，输入例如 `[{"id":"2612.10944","version":1,"depth":3}]`。未筛选者只能显式人工指定，不补造 R/T。D-hard 须额外提供 `"override_exclusion":true`。人工选择占常规预算，超额显式报错。可用 `--l2-a`、`--l2-b`、`--l2-supplementary`、`--l2-history`、`--l3-a`、`--l3-b`、`--history-days` 调整初始参数。

`paper_analysis_scheduler.build_plan` 接受多份经验证的 C6 结果和与之一一对应的原筛选 `inputs`。实验 CLI 固定为 H2／S4-B，便于复现 F1。状态按基础 ID 与版本记录最新尝试、最近成功和既有成功记录。同版本、同内容且有正文 SHA-256 的成功 L2 不重新规划。新版本标记 `version_changed`，文件字节变化本身无法确认科研内容变化。`planned`、`fetching`、`acquired`、`acquisition_failed`、`parsed`、`l2_completed`、`l3_completed` 是独立状态。此阶段只写获取相关状态。进程退出前发布诊断快照，尚未发布的运行状态不具备跨 Runner 检查点。

## 下载与结构核验

- 仅请求 `https://arxiv.org/html/<id>v<n>`、`https://arxiv.org/pdf/<id>v<n>` 和实时 `robots.txt`。每次请求、重试和重定向都计数。重定向不能改变官方主机或文档版本，也不会回退到无版本全文。禁止抓取论文里的其他链接与资源。
- 本地独占锁和单连接串行请求，至少间隔 15 秒，同时遵守实时爬虫规则和 `Retry-After`。遇 403、429 等访问限制或连续临时故障会停止，不切换镜像。GitHub Actions 会检查现有 arXiv 工作流是否运行或排队。该预检无法锁住之后才启动的独立工作流，安排实验时应避开生产采集窗口。
- 默认每批最多 30 篇、100 个 HTTP 请求、HTML 20 MiB、PDF 100 MiB、累计 1 GiB、单请求 30 秒、临时错误最多 2 次重试、全批 25 分钟。CLI 提供 `--max-papers`、`--max-requests`、`--html-max-bytes`、`--pdf-max-bytes`、`--max-total-bytes`、`--request-timeout-seconds`、`--max-retries`、`--max-runtime-seconds` 和 `--interval-seconds`。可降低硬上界，访问间隔可加长。以流式实际字节数核验，受底层连接／读取超时粒度限制。
- 版本证据须来自明确的文档标识或有版本的文档身份元数据。记录请求标识、返回版本、最终 URL、判定依据、时间、SHA-256、字节与已知许可证来源。HTTP 200、请求 URL、原始 ETag 和无版本 canonical 不足以核验版本。PDF 只检查基础签名、结束标记与可读取身份元数据，缺少版本证据时保持 `version_unverified`，没有解析全文。
- HTML 检查正文容器、标题、摘要、正文字符、章节层次、MathML／LaTeX、表格与单元格、图片引用及图注、附录、参考文献、占位符、转换错误和截断线索。没有某一种可选结构不会单独判失败。`structural_pass` 与 `structural_warning` 只描述可见 DOM。测试未下载图片，真实公式和表格是否忠实仍需人工抽查。
- 原始文件仅在仓库外的用户专用缓存保存，默认目录权限 0700。可用且版本确认的文件才进入可复用缓存。已有可靠诊断可跨运行恢复，恢复后的 Runner 未必有原始文件。默认公开产物只含元数据、统计、诊断和哈希。许可未知或仅 arXiv 分发许可的文件不再分发。未使用公开 Actions Cache。

### 官方访问路径核验

核对了 arXiv 官方文档维护仓库，以及两台官方主机的实时 `robots.txt`。官方资料推荐按允许的服务和范围开展程序化访问，语料级批量下载提供 S3。主站允许 HTML 和 PDF，通用爬虫间隔 15 秒。实时 export 主机对通用爬虫声明 `Disallow: /`，因此未请求其全文路径。直接访问 `info.arxiv.org` 受当前环境代理限制，改核对同一官方文档的固定源码。[数据访问说明](https://github.com/arXiv/arxiv-docs/blob/cec7952fa617e44e7de20de898a00ec09e422db0/source/help/bulk_data.md) · [API 条款](https://github.com/arXiv/arxiv-docs/blob/cec7952fa617e44e7de20de898a00ec09e422db0/source/help/api/tou.md) · [爬虫说明](https://github.com/arXiv/arxiv-docs/blob/cec7952fa617e44e7de20de898a00ec09e422db0/source/help/robots.md)

对独立路径样本 `2407.21783v1` 做了串行 HEAD，间隔至少 15 秒，未跟随重定向或重试。主站 HTML 与 PDF 均返回 HTTP 200，MIME 分别为 `text/html; charset=utf-8` 和 `application/pdf`。响应的 canonical 均无版本号。核验未下载正文，因此只确认路径与类型，无法判断实际样本的版本、结构或覆盖率。

## 实验运行

本地使用已经下载的固定 ZIP 文件。准备程序校验哈希并从固定 Git 归档提取论文，结果目录必须是新目录。

```bash
python -m scripts.fulltext_experiment_inputs prepare \
  --filter-zip /tmp/H2.zip --signals-zip /tmp/S4-B.zip \
  --output-dir /tmp/f1-inputs
python -m paper_fulltext_experiment \
  --mode plan-only --sample daily --batch 1 \
  --filter /tmp/f1-inputs/h2.zip --signals /tmp/f1-inputs/s4-b.zip \
  --archive-dir /tmp/f1-inputs/archives --output-dir /tmp/f1-a0
```

输出依次为 `analysis_plan.json`、`acquisition_state.json`、`acquisition_summary.json`、`manifest.json`。清单为三个数据文件保存 SHA-256。清单自身由 Actions Artifact 的摘要覆盖。各轮保存代码、归档、H2/S4-B 的固定指纹和实际运行时间。

审核后，在 GitHub Actions 选择 **Paper Fulltext Acquisition Experiment**。首次的手动入口需要工作流已存在于默认分支。

| 阶段 | 参数 | 使用条件 |
| --- | --- | --- |
| F1-A0 | `mode=plan-only`、`sample=daily`、`batch=1` | 离线生成计划 |
| F1-A1 | `mode=html-only`、`sample=daily`、`batch=1` | 避开生产和其他 arXiv 采集，运行首批 30 篇 |
| F1-A1 重试 | 同上，并填此前的 `previous_run_id` | 校验诊断来源和指纹后只重试未取得可靠结果的目标 |
| F1-A2 | `mode=html-only`、`sample=extended`、`batch=2` 至 `5` | 人工审核首批真实 HTML 结果后，填上一轮 ID 并勾选 `first_batch_reviewed` |
| PDF 小样本 | `mode=pdf-fallback`、原样本和批次 | 填已完成 HTML 检查的运行 ID 并勾选审核。每轮最多 5 个有明确兜底依据的目标 |

139 篇按固定次序分为 30／30／30／30／19，首批与 F1-A1 相同。恢复验证同仓库、工作流、运行、代码、SHA-256 清单和固定输入，压缩包白名单不包含正文。Workflow Job 上限 40 分钟，获取 Step 上限 30 分钟。上报 HTML 可获取率、结构通过率和固定样本累计覆盖率，同时区分有正文未确认版本、明确缺失、临时失败、未完成、需 PDF、实际请求和重试。版本不匹配的正文不计入可获取分子。未请求或预算跳过保留在固定样本覆盖分母。

## F1-A0 固定离线结果

H2 `48316615906 / 16292200872` 和 S4-B `48494535804 / 16376546258` 的 ZIP 哈希均已核验。归档提交为 `2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000`，`analysis_date=2026-12-08`，C6 评估时间为 `2026-12-10T07:19:18.385849+00:00`。实际 L2 为 A 23、B 4、补充审阅 3、历史 0。三个历史缺额由当日 A 补足，214 篇无筛选结果的历史论文未参与。L3 是其中 A 4、B 1。扩展计划恰有 A 126、B 8、补充审阅 5。F1-A1、F1-A2 的真实获取及 PDF 小样本尚未启动。

| L2 顺序 | arXiv ID 和版本 | 论文标题 | R/T | 原分类 | C6 队列和位置 | 入选原因 | 深度 |
| ---: | --- | --- | --- | --- | --- | --- | --- |
| 1 | `2612.10944v1` | JAM: A Joint-Embedding Predictive Action Model for Visual Robot Control | 5/5 | A | A 1 | 当日 C6 队列，原名额 | L2 + L3 |
| 2 | `2612.11656v1` | UniWAVE: Unifying World as Video for Embodied Intelligence | 5/5 | A | A 2 | 当日 C6 队列，原名额 | L2 + L3 |
| 3 | `2612.11069v1` | RoboWorld100: Learning and Evaluating Robot World Models from Diverse Play | 5/5 | A | A 3 | 当日 C6 队列，原名额 | L2 + L3 |
| 4 | `2612.10741v1` | WE-Dream: Generalizable Humanoid World-Action Models with Latent-Action Pretraining and Routed Attention | 5/5 | A | A 4 | 当日 C6 队列，原名额 | L2 + L3 |
| 5 | `2612.09925v1` | ConAct: Contact as Action for Multi-Fingered Robot Hand Policies from Human Videos | 5/5 | A | A 5 | 当日 C6 队列，原名额 | L2 |
| 6 | `2612.09794v1` | Decoupling Spatial Memory in Navigation World Models | 5/5 | A | A 6 | 当日 C6 队列，原名额 | L2 |
| 7 | `2612.09718v1` | DexWAM: Learning General Dexterous World Action Model from Egocentric Human Data | 5/5 | A | A 7 | 当日 C6 队列，原名额 | L2 |
| 8 | `2612.09657v1` | Zero-Shot Control from Latent World Models via Compiled Transition Memory | 5/5 | A | A 8 | 当日 C6 队列，原名额 | L2 |
| 9 | `2612.09653v1` | TouchWAM: Unification Unlocks Scale for Tactile Dexterous World Action Models | 5/5 | A | A 9 | 当日 C6 队列，原名额 | L2 |
| 10 | `2612.09437v1` | Hear the Contact: Retargeting Human Hand Motion and Sound to a Dexterous Robot Hand with an Acoustic World Model | 5/5 | A | A 10 | 当日 C6 队列，原名额 | L2 |
| 11 | `2612.09185v1` | RoboMOPD: Interaction-Efficient Multi-Teacher On-Policy Distillation for Flow-Based Vision-Language-Action Models | 5/5 | A | A 11 | 当日 C6 队列，原名额 | L2 |
| 12 | `2612.09138v1` | THING: Driving Frozen Vision-Based Robot Policies by Active Touch | 5/5 | A | A 12 | 当日 C6 队列，原名额 | L2 |
| 13 | `2612.09072v1` | From Foresight to Insight: Grounding Robotic Manipulation in Physical Dynamics | 5/5 | A | A 13 | 当日 C6 队列，原名额 | L2 |
| 14 | `2612.08038v1` | LAGEN: Are Vision-Language Agents Latency Aware? | 5/5 | A | A 14 | 当日 C6 队列，原名额 | L2 |
| 15 | `2612.11024v1` | R$^2$SI: Recursive Robot Self-Improvement for Generalizable Embodied Agents | 5/5 | A | A 15 | 当日 C6 队列，原名额 | L2 |
| 16 | `2612.10940v1` | OneExo: From One Demonstration to Generalizable Humanoid Loco-Manipulation with Exocentric Imagination | 5/5 | A | A 16 | 当日 C6 队列，原名额 | L2 |
| 17 | `2612.08770v1` | TopoDex: Topology-Structured Action Generation for Dexterous Vision-Language-Action Models | 5/5 | A | A 17 | 当日 C6 队列，原名额 | L2 |
| 18 | `2612.11135v1` | AnyWM: One World Model Reads Any VLA's Trajectory to Anticipate Hidden Motion | 5/5 | A | A 18 | 当日 C6 队列，原名额 | L2 |
| 19 | `2612.11015v1` | W-MoE: Predictive World-Model-Grounded Routing for Residual Flow Skill Experts | 5/5 | A | A 19 | 当日 C6 队列，原名额 | L2 |
| 20 | `2612.10559v1` | LinearEWM: Linear-Time Action-Conditioned Embodied World Model as Robot Simulator | 5/5 | A | A 20 | 当日 C6 队列，原名额 | L2 |
| 21 | `2612.11710v1` | How Should We Scale Visual Generation at Test Time? Depth, Breadth, and Hybrid Strategies | 3/4 | B | B 1 | 当日 C6 队列，原名额 | L2 + L3 |
| 22 | `2612.10255v1` | Fitting Execution Length to Inference Time for Asynchronous Visuomotor Policies | 3/4 | B | B 2 | 当日 C6 队列，原名额 | L2 |
| 23 | `2612.10789v1` | Camera-Agnostic Robot Navigation via Cross-Embodiment Transfer | 3/4 | B | B 3 | 当日 C6 队列，原名额 | L2 |
| 24 | `2612.10438v1` | TCSC: Time-Consistent Synchronization and Completion for Bridging the Temporal Sim-to-Real Gap in Embodied Intelligence | 3/4 | B | B 4 | 当日 C6 队列，原名额 | L2 |
| 25 | `2612.11709v1` | WorldGround3D: Any-Prompt Monocular 3D Grounding in the Wild | 3/3 | C | supplementary 1 | 当日 C6 队列，原名额 | L2 |
| 26 | `2612.08583v1` | Who Moved the Robot? Humanoid Datasets Remember Their Operators | 3/3 | C | supplementary 2 | 当日 C6 队列，原名额 | L2 |
| 27 | `2612.10961v1` | GUAVA: GUiding Adaptation to Virtually Any Modality | 3/3 | C | supplementary 3 | 当日 C6 队列，原名额 | L2 |
| 28 | `2612.10458v1` | Patch, Don't Retrain: Can LLM Agents Program the Weights of a Complex Robot Policy? | 5/5 | A | A 21 | 当日 C6 队列，补历史缺额 | L2 |
| 29 | `2612.10340v1` | Bridge-WAM: Bridging Predictive World Modeling and One-Step Vision-Language-Action Control | 5/5 | A | A 22 | 当日 C6 队列，补历史缺额 | L2 |
| 30 | `2612.10326v1` | From Editable Task Rules to Robot Videos: A Spatiotemporal Code World Model | 5/5 | A | A 23 | 当日 C6 队列，补历史缺额 | L2 |

L3 顺序为 `2612.10944v1`、`2612.11656v1`、`2612.11069v1`、`2612.10741v1`、`2612.11710v1`。
