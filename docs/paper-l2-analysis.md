# L2 全文科研分析

L2 依据固定版本 PaperDocument 形成快速概览、详细分析和结构化科研数据。概览共用全文复评字段，训练数据、规模、Benchmark 和关键数字直接来自相应结构化条目。L3 自动选拔在 L2 完成后计算。

## 接口与数据

安装实验依赖 `python -m pip install -r requirements-l2.txt`。全文入口沿用已有的 Requests 和 BeautifulSoup。生产日报及实验获取工作流的依赖均无需修改。

| 接口 | 输入与输出 |
| --- | --- |
| `prepare_l2(document, target, markdown=None, protocol=...)` | 验证固定 ID、版本、归档标题指纹及官方来源。提供私有 Markdown 时须与 PaperDocument 的完整投影相符。返回确定性的 `L2Request`。原调用默认 V1，模型对照实验显式使用 V2 |
| `run_l2(request, backend)` | 调用已显式注入的后端一次，校验返回的 JSON、版本、输入哈希和证据。失败返回 `failed` 和原因。有效输出记录模型、Schema、Prompt、L1 规则、解析器版本和哈希 |
| `compare_reassessment(result, l1)` | 读出原 L1 保存的字段，独立计算 L2 分类、分数差和是否改变类别。L1 未生成的理由保持缺失，对应评分不存在时差值为 null |
| `record_l2_completion(state, result)` | 仅接受由正式适配器产生、通过校验的结果，并验证已持久化的正文、PaperDocument 和 Markdown 哈希。Mocks 及失败结果无法写入 `l2_completed` |
| `select_l3(plan, results, manual=(), mock=False, state=None)` | 按当天有效 L2 候选返回自动队列、额外人工队列、未完成原因、评分对照和可用名额。正式模式要求匹配的 `l2_completed` 状态，`mock=True` 只生成模拟计划 |

请求把完整 Markdown、可见 Block ID、官方来源、解析警告和必要的哈希送入模型。正文、方法、实验及附录不裁剪，沿用解析器默认省略参考文献列表的规则。输入 SHA-256 根据 UTF-8、键排序的紧凑 JSON 计算，覆盖回填哈希前的论文 ID、版本、来源元数据、可见 Block ID 和完整 Markdown。L1 评分、分类、理由、C6 位置、社区关注度和资源级别均保留在调度侧。

## V1 与 V2 输出协议

| 字段 | V1 模型响应 | V2 模型响应及保存方式 |
| --- | --- | --- |
| 身份和版本 | 回填 `paper`、`input_sha256` 和 `schema_version` | 模型省略这些字段。程序绑定请求中的 ID、版本、输入哈希，并保存为 `paper-l2-analysis-normalized-v2` |
| 段落和语义 | `status/items/reason` 包装，陈述含 `kind` | 模型直接写 `text/block_ids` 数组。程序按字段补充 `Fact`、`Analysis`、`Recommendation`，并生成报告使用的包装 |
| 缺失信息 | 状态与原因按栏目填写 | 空数组可在独立 `missing_information` 对应栏目填写 `not_reported`、`insufficient_parse` 或 `not_applicable`，并提供原因。未说明时保存 `unknown`。非空数组是 `reported`，与缺失声明同时出现会拒绝 |
| 训练与实验 | 结构化条目，部分元数据键必填 | 保留结构化任务、数值和引用。适用字段的 `unit`、`condition`、`benchmark`、`dataset`、`baseline` 可省略，保存为 JSON `null` |
| 全文复评 | R/T 整数、理由、引用、硬排除及不确定性 | 规则相同。硬排除或不确定为 `true` 时提供对应说明及证据 |

V2 要求贡献、研究标签、推荐理由、非空动机和方法、两项复评及所有分析栏目。训练、实验、证据与局限、科研启发等栏目可以确实无材料。实验协议和主要实验结果可分别说明缺失原因。Block ID 校验确认引用在输入中可见，引用是否支持事实仍由人工核对。历史 V1 文件保留原格式。 [V1 Schema](../schemas/paper-l2-analysis-v1.json) · [V1 示例](examples/paper-l2-analysis-v1.json) · [V2 Schema](../schemas/paper-l2-analysis-v2.json) · [V2 示例](examples/paper-l2-analysis-v2.json)

## 完整 Prompt

系统消息由对应的 L2 模板、当前 L1 Prompt 中第 1–5 节以及对应的 JSON Schema 组合。V2 另附一份合成合法 JSON 示例。L1 研究方向、硬性排除、条件保留及 R/T 定义直接引用原文。仅将两处关于依据摘要的上下文改为依据全文。L2 的 R/T 均为 0–5 整数。程序复用既有分类函数，硬排除优先于分数。可用以下命令输出实验使用的完整系统消息。

```bash
python -c 'from paper_l2_analysis import PROMPTS, V2; print(PROMPTS[V2])'
```

校验在程序端完成。`MockModelBackend` 和实验用的百炼适配器共享 V2 校验规则，模拟结果保持独立状态。归档包含 `prompt_version`、`prompt_sha256`、`model_output_schema_version`、保存用 `schema_version` 及 `adapter_version`。 [V1 Prompt](../prompts/paper-l2-analysis-v1.md) · [V2 Prompt](../prompts/paper-l2-analysis-v2.md) · [共用 L1 规则](../prompts/paper-filter-v3.0.3.md)

## 动态 L3

每日 L2 预算沿用 30，原计划中的 `l3` 含五篇预选对照，标记为 `preview_pending_l2`。L2 之后，A 类先按全文 R、再按 T，B 类先按全文 T、再按 R。同分时按 C6 社区关注度、开源资源及原始输入顺序排序，最后按 arXiv ID 确定顺序。自动名额为 A 四篇、B 一篇，双方可互补。有效 A/B 不足时空置名额。

人工请求采用 `{"id":"2612.10944","version":1,"reason":"人工复查理由"}`。必须匹配当日 L2 计划版本。若仍缺有效 L2，记录 `pending_valid_l2`。已有自动入选或重复请求去重。人工追加名额、在选拔步骤发生的调用数及未执行的 L3 成本独立记录。

## 离线验证

固定使用 T3-B2 十篇 ID 及顺序，包括原五篇 L3 预选。单元测试为它们构造合成 PaperDocument 和 Mock 响应，覆盖评分变化、证据校验、出错隔离、4+1 双向互补、C6 次级排序及人工去重。合成 JSON 采用其一的论文 ID 展示数据形状，其中标题、数据集、实验和哈希仅作示例。 [固定十篇原计划](paper-document-parser.md)

```bash
python -m unittest discover -s tests -v
git diff --check
```

V2 的离线回放用 Full 运行 48948281554 的技术 Artifact `16606018622`。核对 ZIP SHA-256 `6677331625623eabe15162667ead356e4ddf17f064e0e3572092b342ddeb204f` 后，将 14 份已保存分析转写为 V2 模型协议，再通过适配器检查内容和引用保持一致。该回放使用归档已校验过的引用，私有 PaperDocument 不在 Artifact 中。真实模型在 V2 下的通过率仍待实验。 [历史运行](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48948281554)

真实模型对照另由手动实验工作流执行，含区域和价格预检、隔离状态及匿名报告。 [T3-C2 对照实验](paper-l2-model-comparison.md)
