# 独立科研关联评审

## 样本与使用方法

[30 对参考判断](../../research_eval/pairs.json)固定于 `f12ad288b0aa03b1f14eb10d07363a63d51c8f23` 的读者可见版本。按论文库的标题与摘要选题，先在独立评审中锁定 10 组、共 40 个 ID 和开发/留出归属，再据对应版本原文的技术与实验段落检查理由。选择及标注阶段没有读取待测推荐结果、排序器源码或用它生成标签。两个集合的论文 ID 完全分离，但题材有交集。开发人员本身能看见全库，不能视为双盲。评审由单个独立 AI 评审者完成，缺少第二标注者的一致性数据和用户真实点击反馈。

每个锚点 `a` 对应三个候选 `b`，`split` 为 dev 或 test，各 5 个锚点。判据是“如果要读懂这篇的关键方法，是否值得专门对读另一篇”。

- **2，强关联**　研究问题、核心决策或评测对象足够接近，可比较解决路线。仍可能需要控制输入、训练数据、算力或评测协议。
- **1，中等关联**　可指出具体共同机制、可迁移设计或相互补充的实验，但作用阶段、场景或所问问题不同。可保留为探索线索。
- **0，困难负例**　高频词、基础框架、数据形态或基准重叠掩盖了不同的待解释变量，不推荐作为直接的方法对照。并不排除引用、背景阅读或将来发现其他联系。

`reason` 是评审判断。共同用途和差异来自原文，关于可迁移性的表述是待验证建议。`evidence` 按 A、B 顺序给出版本化原文定位。未根据论文明示以外的信息推断继承关系。测试时只把 ID 传给算法，不能让标签、分组、例子次序或解释参与召回和排序。开发集用于调阈值，留出集一次性检查泛化。看过留出错例后的任何进一步调参都应标作回顾性结果。

按等级报告命中数，单列误收的困难负例。三候选排序可以补充同一锚点内的强对弱胜率，同分作平局。缺边须记录，不要以文件顺序破同分。这里没有标注锚点在全库的其他邻居，未标注项不能视为负例。每个集合每个等级只有 5 次判断，且共享锚点，禁止把这里的命中率当成线上 Precision@K、全库召回率或稳定的总体准确率。

## 数据核对

每组集合都有 18 篇关联公开 Markdown 阅读报告，另外 2 篇未绑定报告。抽查时按构建站点的 `library/days` 确定当下的论文版本，并核对同版本 `data/arxiv` 摘要，未采用 L1/L2 的评分作为相关性标签。40 篇中有 14 篇也在 `data/external/discovery.json` 留下记录，同 ID 不另计样本。

**版本回放**　原始公告中 2612.18403 有 12 月 14 日 v1 与 15 日 v2，2612.19314 有 15 日 v1 与 18 日 v2，2612.24820 有 16 日 v1、22 日 v2 与 23 日 v3。该参考集只比较最终入选版本。新库若更新了任一端，先检查版本再复评，不能把此处的证据直接套用到新版或更早的快照。

## 容易误判的例子

- **同名评测，分母不同**。WorldMemory 在 RMBench 上联合训练九个任务，每项 50 条示范、评测 100 轮。MemoryDP 的论文取五个任务逐项训练，也是每项 50 条示范、评测 100 轮。读者只核对示范数会漏掉任务组成和共享策略的区别。见下表 WorldMemory §4.1 和 MemoryDP §V-A。
- **预测语义，不必解码语义**。SLAP 的训练目标含未来语义特征，部署时可直接缓存视频分支、跳过语义解码器。CoLa-WAM 去噪的是未来潜变量残差及动作。两篇都报告 LIBERO-Plus。CoLa-WAM §4.1 明说每个变体取第一个官方初态，SLAP §4.2 报告约一万次扰动评测，单凭这一段无法确认两者逐条配对。
- **对齐输入条件**。EgoUniVerse 与 Comet 都在 Ego-Exo4D 上恢复全身姿态。Comet §3.1 假定相机轨迹已知，EgoUniVerse 还从视频估计相机，直接比较误差会把传感条件和方法混在一起。
- **从评测对象判断关联**。WorldTruth 的一个问题是模拟器会不会把抓取失败演成成功。TwinTrial §4.2 还观察到成功被演成失败。评测设计和样本选择不同，需要在同一组真实成败轨迹上交叉验证两种偏差。WorldTruth 的 HTML 在表 2 后跳到附录，此处只取失败定义和构造方式，不用它推断任何整体错误率。

## 原文定位

逐篇核对 39 份 arXiv HTML 中相关的段落、图表或附录定位。AMiND 的 v1 HTML 返回 404，改读对应 PDF 的第 4–9 页。以下是核读索引，文献缩写仅供定位。未尝试独立复现实验结果。

| 论文或方法 | arXiv 版本 | 方法与实验定位 |
| --- | --- | --- |
| EgoUniVerse | 2612.37754v1 | [§3.2](https://arxiv.org/html/2612.37754v1#S3.SS2) · [§4.2](https://arxiv.org/html/2612.37754v1#S4.SS2) |
| Comet | 2612.25656v1 | [§3.1](https://arxiv.org/html/2612.25656v1#S3.SS1) · [§3.5](https://arxiv.org/html/2612.25656v1#S3.SS5) · [§4.2](https://arxiv.org/html/2612.25656v1#S4.SS2) |
| Mira-Action | 2612.36781v1 | [§3.2](https://arxiv.org/html/2612.36781v1#S3.SS2) · [§3.4](https://arxiv.org/html/2612.36781v1#S3.SS4) · [§4.5](https://arxiv.org/html/2612.36781v1#S4.SS5) |
| Quorum | 2612.25726v1 | [§4.1](https://arxiv.org/html/2612.25726v1#S4.SS1) · [§4.2](https://arxiv.org/html/2612.25726v1#S4.SS2) · [§5.1](https://arxiv.org/html/2612.25726v1#S5.SS1) |
| SLAP | 2612.24777v1 | [§3.1](https://arxiv.org/html/2612.24777v1#S3.SS1) · [图 3](https://arxiv.org/html/2612.24777v1#S3.F3) · [§4.2](https://arxiv.org/html/2612.24777v1#S4.SS2) · [§4.3](https://arxiv.org/html/2612.24777v1#S4.SS3) |
| CoLa-WAM | 2612.26488v1 | [§3.1](https://arxiv.org/html/2612.26488v1#S3.SS1) · [§3.2](https://arxiv.org/html/2612.26488v1#S3.SS2) · [§4.1](https://arxiv.org/html/2612.26488v1#S4.SS1) · [§4.2](https://arxiv.org/html/2612.26488v1#S4.SS2) |
| MEO-WM | 2612.29441v1 | [§3.1](https://arxiv.org/html/2612.29441v1#S3.SS1) · [§3.3](https://arxiv.org/html/2612.29441v1#S3.SS3) · [§4.3](https://arxiv.org/html/2612.29441v1#S4.SS3) |
| Robotic Reward-R1 | 2612.19314v2 | [§3.3](https://arxiv.org/html/2612.19314v2#S3.SS3) · [§4.2](https://arxiv.org/html/2612.19314v2#S4.SS2) · [§4.4](https://arxiv.org/html/2612.19314v2#S4.SS4) |
| Preplay | 2612.21260v1 | [§3.1](https://arxiv.org/html/2612.21260v1#S3.SS1) · [§3.2](https://arxiv.org/html/2612.21260v1#S3.SS2) · [§5.1](https://arxiv.org/html/2612.21260v1#S5.SS1) |
| Planning from Imitation | 2612.22322v1 | [§3.3](https://arxiv.org/html/2612.22322v1#S3.SS3) · [§4.1](https://arxiv.org/html/2612.22322v1#S4.SS1) · [§4.2](https://arxiv.org/html/2612.22322v1#S4.SS2) · [§4.3](https://arxiv.org/html/2612.22322v1#S4.SS3) · [§5.1](https://arxiv.org/html/2612.22322v1#S5.SS1) |
| A²-JEPA | 2612.28528v1 | [§3.3](https://arxiv.org/html/2612.28528v1#S3.SS3) · [§3.4](https://arxiv.org/html/2612.28528v1#S3.SS4) · [§4.2](https://arxiv.org/html/2612.28528v1#S4.SS2) |
| JEPA 辅助 VLA 技能组合 | 2612.33834v1 | [§4.2](https://arxiv.org/html/2612.33834v1#S4.SS2) · [§5.2](https://arxiv.org/html/2612.33834v1#S5.SS2) |
| WorldMemory | 2612.18403v2 | [§3.1](https://arxiv.org/html/2612.18403v2#S3.SS1) · [§3.2](https://arxiv.org/html/2612.18403v2#S3.SS2) · [§4.1](https://arxiv.org/html/2612.18403v2#S4.SS1) · [§4.2](https://arxiv.org/html/2612.18403v2#S4.SS2) |
| DuplexWAM | 2612.20826v1 | [§3.2](https://arxiv.org/html/2612.20826v1#S3.SS2) · [§3.3](https://arxiv.org/html/2612.20826v1#S3.SS3) · [§4.2](https://arxiv.org/html/2612.20826v1#S4.SS2) |
| MemoryDP | 2612.20459v1 | [§III-B](https://arxiv.org/html/2612.20459v1#S3.SS2) · [§III-D](https://arxiv.org/html/2612.20459v1#S3.SS4) · [§V-A](https://arxiv.org/html/2612.20459v1#S5.SS1) · [§V-B](https://arxiv.org/html/2612.20459v1#S5.SS2) |
| LORE | 2612.26849v1 | [§3.2](https://arxiv.org/html/2612.26849v1#S3.SS2) · [§4.4](https://arxiv.org/html/2612.26849v1#S4.SS4) |
| ProgPrune | 2612.22290v1 | [§3.2](https://arxiv.org/html/2612.22290v1#S3.SS2) · [§3.3](https://arxiv.org/html/2612.22290v1#S3.SS3) · [§4.2](https://arxiv.org/html/2612.22290v1#S4.SS2) |
| CP-VLA | 2612.22363v1 | [§3.2](https://arxiv.org/html/2612.22363v1#S3.SS2) · [§3.4](https://arxiv.org/html/2612.22363v1#S3.SS4) · [§4.3](https://arxiv.org/html/2612.22363v1#S4.SS3) |
| SeamPrune | 2612.25979v1 | [§3.3](https://arxiv.org/html/2612.25979v1#S3.SS3) · [§4.3](https://arxiv.org/html/2612.25979v1#S4.SS3) |
| RelVerify | 2612.30140v1 | [执行与规范一致性](https://arxiv.org/html/2612.30140v1#Sx3.SSx3) · [仿真评估](https://arxiv.org/html/2612.30140v1#Sx4.SSx1) |
| AMiND | 2612.24836v1 | [§3.3 第 6 页](https://arxiv.org/pdf/2612.24836v1#page=6) · [§4.1–4.2 第 8 页](https://arxiv.org/pdf/2612.24836v1#page=8) |
| State-WAM | 2612.36341v1 | [§3.1](https://arxiv.org/html/2612.36341v1#S3.SS1) · [§3.2](https://arxiv.org/html/2612.36341v1#S3.SS2) · [§4.2](https://arxiv.org/html/2612.36341v1#S4.SS2) |
| RoboMemo | 2612.14388v1 | [§3.3](https://arxiv.org/html/2612.14388v1#S3.SS3) · [§3.4](https://arxiv.org/html/2612.14388v1#S3.SS4) · [§4.3](https://arxiv.org/html/2612.14388v1#S4.SS3) · [附录 A.1](https://arxiv.org/html/2612.14388v1#A1.SS1) |
| CadenceKV | 2612.31771v1 | [§IV-B](https://arxiv.org/html/2612.31771v1#S4.SS2) · [§V-C](https://arxiv.org/html/2612.31771v1#S5.SS3) |
| σ-Shift | 2612.18007v1 | [§3.3](https://arxiv.org/html/2612.18007v1#S3.SS3) · [§4.1](https://arxiv.org/html/2612.18007v1#S4.SS1) |
| L1FT | 2612.27170v1 | [§3.1](https://arxiv.org/html/2612.27170v1#S3.SS1) · [§4.5](https://arxiv.org/html/2612.27170v1#S4.SS5) |
| Flow-GRO | 2612.30686v1 | [§3.3](https://arxiv.org/html/2612.30686v1#S3.SS3) · [§4.1](https://arxiv.org/html/2612.30686v1#S4.SS1) |
| DAPC | 2612.30083v1 | [§3.1](https://arxiv.org/html/2612.30083v1#S3.SS1) · [§5.1](https://arxiv.org/html/2612.30083v1#S5.SS1) |
| PlanSpan | 2612.36206v1 | [§III-B](https://arxiv.org/html/2612.36206v1#S3.SS2) · [§III-D](https://arxiv.org/html/2612.36206v1#S3.SS4) · [§V-A](https://arxiv.org/html/2612.36206v1#S5.SS1) |
| WM-Horizon | 2612.24268v1 | [§4.2](https://arxiv.org/html/2612.24268v1#S4.SS2) · [§4.3](https://arxiv.org/html/2612.24268v1#S4.SS3) · [§5.2](https://arxiv.org/html/2612.24268v1#S5.SS2) |
| 风险控制内置停止 | 2612.19947v1 | [§2.2](https://arxiv.org/html/2612.19947v1#S2.SS2) · [§3.2](https://arxiv.org/html/2612.19947v1#S3.SS2) · [§4.1](https://arxiv.org/html/2612.19947v1#S4.SS1) |
| HorizonPrune | 2612.21026v1 | [§3.2](https://arxiv.org/html/2612.21026v1#S3.SS2) · [§4.6](https://arxiv.org/html/2612.21026v1#S4.SS6) |
| WorldTruth | 2612.11851v1 | [§3](https://arxiv.org/html/2612.11851v1#S3) · [§4.1](https://arxiv.org/html/2612.11851v1#S4.SS1) · [表 2](https://arxiv.org/html/2612.11851v1#S4.SS1.tab1) |
| TwinTrial | 2612.26425v1 | [§3.3](https://arxiv.org/html/2612.26425v1#S3.SS3) · [§4.2](https://arxiv.org/html/2612.26425v1#S4.SS2) |
| SAFE / SurgVerse | 2612.25474v1 | [§3.3](https://arxiv.org/html/2612.25474v1#S3.SS3) · [§4.3](https://arxiv.org/html/2612.25474v1#S4.SS3) |
| ReSET | 2612.24820v3 | [§3.2](https://arxiv.org/html/2612.24820v3#S3.SS2) · [§4.3](https://arxiv.org/html/2612.24820v3#S4.SS3) |
| VSAS | 2612.16143v1 | [§3.1](https://arxiv.org/html/2612.16143v1#S3.SS1) · [§4.3](https://arxiv.org/html/2612.16143v1#S4.SS3) · [§5.1](https://arxiv.org/html/2612.16143v1#S5.SS1) |
| VSD | 2612.35168v1 | [§4.3](https://arxiv.org/html/2612.35168v1#S4.SS3) · [§4.4](https://arxiv.org/html/2612.35168v1#S4.SS4) · [§5.1](https://arxiv.org/html/2612.35168v1#S5.SS1) |
| SAVER | 2612.16278v1 | [§3.3](https://arxiv.org/html/2612.16278v1#S3.SS3) · [§3.4](https://arxiv.org/html/2612.16278v1#S3.SS4) · [§4.4](https://arxiv.org/html/2612.16278v1#S4.SS4) |
| 低比特 VLA 逐层隔离 | 2612.35884v1 | [§3.2](https://arxiv.org/html/2612.35884v1#S3.SS2) · [§5.1](https://arxiv.org/html/2612.35884v1#S5.SS1) |
