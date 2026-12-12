# L2 全文科研分析

L2 依据固定版本 PaperDocument 形成快速概览、详细分析和结构化科研数据。概览共用全文复评字段，训练数据、规模、Benchmark 和关键数字直接来自相应结构化条目。L3 自动选拔在 L2 完成后计算。

## 接口与数据

安装实验依赖 `python -m pip install -r requirements-l2.txt`。全文入口沿用已有的 Requests 和 BeautifulSoup。生产日报及实验获取工作流的依赖均无需修改。

| 接口 | 输入与输出 |
| --- | --- |
| `prepare_l2(document, target, markdown=None)` | 验证固定 ID、版本、归档标题指纹及官方来源。提供私有 Markdown 时须与 PaperDocument 的完整投影相符。返回确定性的 `L2Request` |
| `run_l2(request, backend)` | 调用已显式注入的后端一次，校验返回的 JSON、版本、输入哈希和证据。失败返回 `failed` 和原因。有效输出记录模型、Schema、Prompt、L1 规则、解析器版本和哈希 |
| `compare_reassessment(result, l1)` | 读出原 L1 保存的字段，独立计算 L2 分类、分数差和是否改变类别。L1 未生成的理由保持缺失，对应评分不存在时差值为 null |
| `record_l2_completion(state, result)` | 仅接受由正式适配器产生、通过校验的结果，并验证已持久化的正文、PaperDocument 和 Markdown 哈希。Mocks 及失败结果无法写入 `l2_completed` |
| `select_l3(plan, results, manual=(), mock=False, state=None)` | 按当天有效 L2 候选返回自动队列、额外人工队列、未完成原因、评分对照和可用名额。正式模式要求匹配的 `l2_completed` 状态，`mock=True` 只生成模拟计划 |

请求把完整 Markdown、可见 Block ID、官方来源、解析警告和必要的哈希送入模型。正文、方法、实验及附录不裁剪，沿用解析器默认省略参考文献列表的规则。输入 SHA-256 根据 UTF-8、键排序的紧凑 JSON 计算，覆盖回填哈希前的论文 ID、版本、来源元数据、可见 Block ID 和完整 Markdown。L1 评分、分类、理由、C6 位置、社区关注度和资源级别均保留在调度侧。

输出 Schema 使用 JSON Schema Draft 2020-12。陈述区分 `Fact`、`Analysis`、`Recommendation`，实验证据保留数值、单位、比较条件及可用基线。未报告、解析信息不足及不适用分别以 `not_reported`、`insufficient_parse`、`not_applicable` 记录，并附解释。`reported` 必须含对应正文或结构化条目。Block 校验只确认模型能看到该 ID，引用能否支持结论仍待人工审阅。 [L2 Schema](../schemas/paper-l2-analysis-v1.json) · [合成完整输出](examples/paper-l2-analysis-v1.json)

## 完整 Prompt

系统消息由 L2 模板、当前 L1 Prompt 中第 1–5 节以及同一份 JSON Schema 组合。L1 研究方向、硬性排除、条件保留及 R/T 定义直接引用原文。仅将两处关于依据摘要的上下文改为依据全文。L2 的 R/T 均为 0–5 整数。程序复用既有分类函数，硬排除优先于分数。可用以下命令输出实际完整系统消息。

```bash
python -c 'from paper_l2_analysis import SYSTEM_PROMPT; print(SYSTEM_PROMPT)'
```

模型不能通过输出声明成功状态。当前仅提供本地 `MockModelBackend` 和供后续接入的抽象 `LiveModelBackend`。真实调用来源的可信度由后续应用配置的适配器保证。结构校验不能证明某段 JSON 来自真实服务。 [L2 Prompt 模板](../prompts/paper-l2-analysis-v1.md) · [共用 L1 规则](../prompts/paper-filter-v3.0.3.md)

## 动态 L3

每日 L2 预算沿用 30，原计划中的 `l3` 含五篇预选对照，标记为 `preview_pending_l2`。L2 之后，A 类先按全文 R、再按 T，B 类先按全文 T、再按 R。同分时按 C6 社区关注度、开源资源及原始输入顺序排序，最后按 arXiv ID 确定顺序。自动名额为 A 四篇、B 一篇，双方可互补。有效 A/B 不足时空置名额。

人工请求采用 `{"id":"2612.10944","version":1,"reason":"人工复查理由"}`。必须匹配当日 L2 计划版本。若仍缺有效 L2，记录 `pending_valid_l2`。已有自动入选或重复请求去重。人工追加名额、在选拔步骤发生的调用数及未执行的 L3 成本独立记录。

## 离线验证

固定使用 T3-B2 十篇 ID 及顺序，包括原五篇 L3 预选。单元测试为它们构造合成 PaperDocument 和 Mock 响应，覆盖评分变化、证据校验、出错隔离、4+1 双向互补、C6 次级排序及人工去重。合成 JSON 采用其一的论文 ID 展示数据形状，其中标题、数据集、实验和哈希仅作示例。 [固定十篇原计划](paper-document-parser.md)

```bash
python -m unittest discover -s tests -v
git diff --check
```

本阶段没有选定模型，未测量 Token、费用、长上下文接收能力或真实科研分析质量。模拟选拔不会写入正式完成状态。

真实模型对照另由手动实验工作流执行，含区域和价格预检、隔离状态及匿名报告。 [T3-C2 对照实验](paper-l2-model-comparison.md)
