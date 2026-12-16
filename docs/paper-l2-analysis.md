# L2 全文科研分析

L2 依据固定版本 PaperDocument 形成快速概览、详细分析和结构化科研数据。概览共用全文复评字段，训练数据、规模、Benchmark 和关键数字直接来自相应结构化条目。L3 自动选拔在 L2 完成后计算。

## 接口与数据

安装实验依赖 `python -m pip install -r requirements-l2.txt`。全文入口沿用已有的 Requests 和 BeautifulSoup。生产日报及实验获取工作流的依赖均无需修改。

| 接口 | 输入与输出 |
| --- | --- |
| `prepare_l2(document, target, markdown=None, protocol=..., archive_abstract=None, prompt_version=None)` | 验证固定 ID、版本、归档标题指纹及官方来源。私有 Markdown 须与 PaperDocument 完整投影相符。原调用默认 V1。对照实验使用 V2，`content_validation` 和 `concise_validation` 显式使用 V3 并校验归档摘要 |
| `run_l2(request, backend)` | 调用已显式注入的后端一次，校验返回的 JSON、版本、输入哈希和证据。失败返回 `failed` 和原因。有效输出记录模型、Schema、Prompt、L1 规则、解析器版本和哈希 |
| `compare_reassessment(result, l1)` | 读出原 L1 保存的字段，独立计算 L2 分类、分数差和是否改变类别。L1 未生成的理由保持缺失，对应评分不存在时差值为 null |
| `record_l2_completion(state, result)` | 仅接受由正式适配器产生、通过校验的结果，并验证已持久化的正文、PaperDocument 和 Markdown 哈希。Mocks 及失败结果无法写入 `l2_completed` |
| `select_l3(plan, results, manual=(), mock=False, state=None)` | 按当天有效 L2 候选返回自动队列、额外人工队列、未完成原因、评分对照和可用名额。正式模式要求匹配的 `l2_completed` 状态，`mock=True` 只生成模拟计划 |

请求把完整 Markdown、可见 Block ID、官方来源、解析警告和必要的哈希送入模型。正文保留方法、实验和正文引文标记，排除附录、补充材料与参考文献列表，引用校验使用同一组可见块。旧版固定实验如需复现应使用原提交，避免将不同输入与历史基线直接比较。输入 SHA-256 根据 UTF-8、键排序的紧凑 JSON 计算，覆盖回填哈希前的论文 ID、版本、来源元数据、可见 Block ID 和完整 Markdown。L1 评分、分类、理由、C6 位置、社区关注度和资源级别均保留在调度侧。

## V1 与 V2 输出协议

| 字段 | V1 模型响应 | V2 模型响应及保存方式 |
| --- | --- | --- |
| 身份和版本 | 回填 `paper`、`input_sha256` 和 `schema_version` | 模型省略这些字段。程序绑定请求中的 ID、版本、输入哈希，并保存为 `paper-l2-analysis-normalized-v2` |
| 段落和语义 | `status/items/reason` 包装，陈述含 `kind` | 模型直接写 `text/block_ids` 数组。程序按字段补充 `Fact`、`Analysis`、`Recommendation`，并生成报告使用的包装 |
| 缺失信息 | 状态与原因按栏目填写 | 空数组可在独立 `missing_information` 对应栏目填写 `not_reported`、`insufficient_parse` 或 `not_applicable`，并提供原因。未说明时保存 `unknown`。非空数组是 `reported`，与缺失声明同时出现会拒绝 |
| 训练与实验 | 结构化条目，部分元数据键必填 | 保留结构化任务、数值和引用。适用字段的 `unit`、`condition`、`benchmark`、`dataset`、`baseline` 可省略，保存为 JSON `null` |
| 全文复评 | R/T 整数、理由、引用、硬排除及不确定性 | 规则相同。硬排除或不确定为 `true` 时提供对应说明及证据 |

V2 要求贡献、研究标签、推荐理由、非空动机和方法、两项复评及所有分析栏目。训练、实验、证据与局限、科研启发等栏目可以确实无材料。实验协议和主要实验结果可分别说明缺失原因。Block ID 校验确认引用在输入中可见，引用是否支持事实仍由人工核对。历史 V1 文件保留原格式。 [V1 Schema](../schemas/paper-l2-analysis-v1.json) · [V1 示例](examples/paper-l2-analysis-v1.json) · [V2 Schema](../schemas/paper-l2-analysis-v2.json) · [V2 示例](examples/paper-l2-analysis-v2.json)

## V3 阅读报告协议

V3 面向约 2–3 分钟的全文速读。Methods 依照真实执行流程按需展开。移除 V2 的单独推荐理由，将五个证据与局限子栏目合并为 Limitations。

| 模块 | 默认阅读字段 |
| --- | --- |
| 整体逻辑 | Task、Motivation、Challenge、Core Idea、Difference |
| 技术方法 | Methods、Base Model、Training Set |
| 实验验证 | Benchmark、Baselines、Results |
| 科研判断 | Limitations、Inspiration |

Task 可逐项说明多任务与各自的场景和输入输出。Difference 单独保留常见路线、最近的方法、具体技术环节变化和证据缺口。Difference 与 Limitations 均区分作者主张和基于证据的分析。Results 要求结果文本及有效 Block ID，允许省略未知的比较条件、单位、基线或其他结构化元数据。给出的数值和引用严格校验，程序保留原值。V3 不要求非学习类论文填写模型输入输出、训练或基座。

必填分析内容为 Task、Core Idea 和 Methods，标签、中文摘要译文及完整 R/T 复评也必填。空栏目可显式说明原文未报告、证据或解析不足、或不适用。缺少说明时保存为 `unknown`，内容与缺失声称冲突时拒绝。核心内容完整率检查 Motivation、Challenge 和 Difference 是否提供内容或明确的缺失原因，并要求已有 Difference 提供常见路线及最近方法，或者标明证据缺口。Training Set、Benchmark 和 Results 则须有实际内容或显式说明 `not_applicable`。例如纯理论论文可以说明没有训练或实验。原文未报告或证据不足仍可通过 Schema 校验，计入核心内容不完整。缺失理由是否合理及引用能否支持结论仍由人工评审。

V3 单次请求正文继续使用完整 PaperDocument 投影，额外附上 SHA-256 相符的可信归档摘要。程序据此绑定新的请求哈希，原有 Markdown、正文及 PaperDocument 哈希相同。中文翻译和全文分析在同一调用返回。翻译的准确性及完整性仍须人工核对。公开报告只包含译文与经筛查的生成内容。默认展开四个阅读模块，正文引用按栏目和条目顺序放在单独的折叠区。中文摘要和 R/T 详细理由也各自折叠。标题区域保留版本固定的 arXiv 链接、研究标签和 R/T 分数。

V3 阅读稿用自然语言串联 Task 和 Difference。Results 默认只显示各条原始 `text`。展开“实验数值与比较条件”可按结果序号逐条核对指标、单位、方法、基线和适用条件。仅有文字结论时没有对应的结构化明细。旧 V3 报告也使用这一展示方式，程序不补写结论或删减正文。

`concise_validation` 使用[精简版 Prompt](../prompts/paper-l2-analysis-v3-concise-1.md) 和[完整合成示例](examples/paper-l2-analysis-v3-concise-1.json)。默认阅读正文目标约 800–1300 字，其中 Methods 默认 300–500 字，其他栏目合计约 500–800 字。方法复杂时可超过 600 字。所有篇幅建议仅用于引导生成，不参与校验、重试或截断。示例默认展示 945 个字符，其中 Methods 329 个字符。

`content_validation` 继续使用原 V3 模板及示例。复现任一系统消息时，请使用对应运行的代码提交。技术产物中 `prompt_version` 标明模板版本，`prompt_sha256` 根据实际系统消息计算，覆盖共用评分规则、Schema 和合成示例。两种 Prompt 共享同一份 V3 输入及校验逻辑。

V3 保存为 `paper-l2-analysis-normalized-v3`。程序根据字段补充语义标签，保留可供原有 R/T 比较及 L3 使用的 `reassessment` 结构。旧协议继续使用各自的 Prompt、校验和呈现方式。 [V3 Schema](../schemas/paper-l2-analysis-v3.json) · [V3 Prompt](../prompts/paper-l2-analysis-v3.md) · [V3 合成示例](examples/paper-l2-analysis-v3.json)

## 完整 Prompt

系统消息由对应的 L2 模板、当前 L1 Prompt 中第 1–5 节以及对应的 JSON Schema 组合。V2 与 V3 各附一份合成合法 JSON 示例。L1 研究方向、硬性排除、条件保留及 R/T 定义直接引用原文。仅将两处关于依据摘要的上下文改为依据全文。L2 的 R/T 均为 0–5 整数。程序复用既有分类函数，硬排除优先于分数。可用以下命令输出 V3 实验使用的完整系统消息。

```bash
python -c 'from paper_l2_analysis import PROMPTS, V3; print(PROMPTS[V3])'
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
