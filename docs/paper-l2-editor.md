# T3-C9 科研编辑器

在 **Paper L2 Model Comparison Experiment** 手动选择 `editor_validation`，其余参数可保持默认。工作流仅下载固定的 Stage 1 技术产物，跳过 arXiv 采集、HTML 解析、Stage 1 生成和 L3 选拔。编辑使用北京区 `qwen3.8-flash`，每篇一次主调用，三篇共享一次瞬时错误重试，默认并发 2。沿用现有模型目录核验、费用预检、请求前预留、usage 结算和退避机制。默认每次上限 32768 Token，最多四次生成请求，费用预算 30 元。

## 选样与复现

[Run 48972016991](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48972016991/attempts/1) 的技术产物 `16616253017`，ZIP SHA-256 为 `d293d112e17efcc016f032a7bb368d5876bdabce4066ad235f5caff599ce34ad`。按 `l2_results.json` 原始顺序取每篇首个 validated 结果，不按回答长短或内容选取。三篇均为 M3（qwen3.8-flash）。脚本验证仓库、工作流、运行、产物及 ZIP 摘要，再核对通过标记、论文身份、规范化 V3 版本和单篇 response 的 canonical JSON SHA-256。历史产物过期或校验失败时停止，不重跑 Stage 1。

| 论文 | 固定版本 | Stage 1 正文字符 | response SHA-256 |
| --- | --- | ---: | --- |
| UniWAVE | 2612.11656v1 | 5821 | `6bb6485f03b010fcc0374a3d6fa15e380392f51782330e649f67773c8392a97b` |
| RoboWorld100 | 2612.11069v1 | 6667 | `d06f22828758112f2c95eff83b428f92f08afc3ede348c325082738e38287604` |
| WE-Dream | 2612.10741v1 | 5768 | `08cea17d23a4cd59f81bc0bca0ceb6feb29fda094d9ea41330800ef950225149` |

## 内容与证据

[编辑 Prompt](../prompts/paper-l2-editor-v1.md) 只接收原分析的十三栏，统一为条目数组，移除 Block ID。摘要译文、标签和 R/T 从原报告直接展示。参见[合成源分析](examples/paper-l2-analysis-v3-concise-1.json)及[对应编辑回答](examples/paper-l2-editor-v1.json)。

普通条目为 `{"text":"…","refs":[1,2]}`，编号从 1 开始且仅在本栏有效。程序继承对应条目的 Block ID 并按出现顺序去重。Results 为所选结果编号数组，表格按原条目提取，不重新计算数值。无结构化结果值时显示原结论。空栏目沿用原缺失说明。程序检查栏目、条目编号、非空证据、判断来源和数字写法。关联有效性按已检查条目计，遇到首个错误停止。数字检查可能拒绝等价改写，也不能发现数字错配、遗漏限定或其他语义错误，需人工核查。

## 产物

- `review.md` 默认展开编辑稿，折叠编辑引用和完整原稿。编辑失败时直接展示原稿。
- `editor_results.json` 逐篇保存原始 Stage 1 response 及哈希、编辑输入哈希、编辑结果与继承证据、状态、校验和各次调用记录。before 和 after 按十三栏统计可见字符，结果表计单元格文本，不计表头、Markdown 或折叠内容。retained_fraction 为编辑后与编辑前之比，reduction_fraction 为 1 减去该比例。回退时不计算压缩指标。
- `experiment_summary.json` 保存来源、编辑模板版本及实际哈希、预算、调用数、用量、时间和估算费用。缺失用量保留未知。每篇完成后更新产物，任一编辑失败时实验返回非零，工作流仍尝试上传。失败响应及思考内容不公开。

离线验证可运行 `python -m unittest discover -s tests -p test_paper_l2_editor.py -v`。Mock 只验证接口与回退，单一源模型和三篇样本无法代表真实编辑质量。

## T3-C10 栏目预算验证

在同一手动工作流选择 `editor_budget_validation`，其余设置保持默认。复用上表的三份 Stage 1 输入及哈希，不重新获取全文或执行 Stage 1。新模式的 `max_output_tokens=auto` 对应每次 8192 Token，仍允许显式指定 1–32768。原 `editor_validation` 保留 V1 提示词、箭头校验和 32768 默认上限。两种模式均为三个主调用、一次共享瞬时重试。实际对照时可将费用预算设为历史运行使用的 2 元。

新模式只替换编辑请求的 Flash 配置，发送 `extra_body={"enable_thinking": false}`。依据阿里云开源的 [DashScope 模型声明](https://github.com/aliyun/iac-code/blob/8bd42a0b295bc47cff500a596009ca132617ffdc/src/iac_code/providers/thinking.py#L602)、[关闭参数实现](https://github.com/aliyun/iac-code/blob/8bd42a0b295bc47cff500a596009ca132617ffdc/src/iac_code/providers/dashscope_provider.py#L206-L215) 和[千问文档镜像](https://github.com/chujianyun/skills/blob/568075a4f515b87d26af65729ca54d8188d07dfe/skills/qianwenai-wiki/references/docs/developer-guides/text-generation/thinking.md#L22-L23)。开发环境直连百炼帮助页返回 403，未发起付费验证。请求设置、服务端返回及观测模式分别记录，实际模式缺少依据时为 unknown。总 Token 用输入加输出，思考 Token 已包含在输出中，缺失用量单列。

[编辑器 V2 Prompt](../prompts/paper-l2-editor-v2.md) · [合成源分析](examples/paper-l2-editor-v2-source.json) · [编辑示例](examples/paper-l2-editor-v2.json)

- 条数优先指导选材。字符按 Unicode 计，含英文、数字、空格和标点。合成示例正文 995 字符，Methods 307 字符，十三栏的字符和条数均在目标内。条数和篇幅偏差只写入诊断，绝不截断或触发额外请求。
- 每篇 `budget_metrics.sections` 记录字符、条数和范围状态。超长因素按条目过多、多任务、原表及限定、单条过长等可观察信息标记，允许重叠，无法确定模型的内部原因。Results 沿用原始数值、单位和比较条件，并保留对应原结论以防结构化字段遗漏重要限定。由此产生的长度也计入正文。
- Task 以来源编号检查遗漏和一一对应，分别统计箭头、自然语言及输入输出线索。线索来自双侧非空箭头、输入输出字样或原输入输出文本出现，未识别不等于内容遗漏。数字校验核对普通条目数字是否来自所引来源，Results 按编号直接取值。引用、数字或判断来源非法仍回退。
- `experiment_summary.json` 汇总编辑成功率、栏目合规情况、超长因素、任务覆盖、数字和证据检查次数。`editor_results.json` 保留每篇各栏长度、条数、Methods 占比、尝试耗时、费用和 usage。统计按实际已检查内容计算，回退报告不参与长度均值。

### 旧版离线回放

[Run 48993167440](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48993167440) 技术产物 16624687033 的 ZIP SHA-256 为 `da7cedee4446dbba0875340adde2ae2349dfb5b4cfaad6def9c788c4e13f4ebe`。原实验成功 2/3，3 次请求、0 次重试，耗时 194.94 秒，输入 14169、输出 35364、其中思考 28956，总计 49533 Token，估算费用 ¥0.1053844。

| 论文 | 原正文 | 按新表格回放 | Methods 字符及回放占比 | 任务覆盖 | 有效关联 | 数字命中 |
| --- | ---: | ---: | --- | --- | --- | --- |
| UniWAVE | 4262 | 4697 | 762 / 16.22% | 3/3 | 38/38 | 40/40 |
| RoboWorld100 | 未保存 | 无法回放 | 未知 | 未知 | 未知 | 未知 |
| WE-Dream | 2874 | 3352 | 483 / 14.41% | 2/2 | 27/27 | 74/74 |

回放将已保存编辑条目还原为 text、refs 和结果编号，重新校验并核对原稿长度。两份旧稿分别有 7 和 3 栏超过建议条数。新表格包含原结论，故同一稿件回放后更长。RoboWorld100 仅留下 `task.input_output` 错误，无法判定原回答是否包含完整输入输出。上述数据不代表 V2 真实生成质量。

## T3-C11 栏目独立恢复

手动选择 `editor_resilient_validation`，其他参数保留默认。仍以相同三份固定分析为输入。只调用关闭思考的 qwen3.8-flash，单次默认和最高均为 8192 Token，三个主请求共享一次瞬时错误重试。没有格式修复请求。旧模式继续使用各自的模板和校验。

[编辑器 V3 Prompt](../prompts/paper-l2-editor-v3.md) · [输入合成分析](examples/paper-l2-editor-v2-source.json) · [示例回答](examples/paper-l2-editor-v3.json)

- 在校验过哈希的单篇分析内，程序按原始栏目与顺序提供稳定的 `source_id`，例如 `methods:02`。标识只在该份分析内有效。用户消息不含全文、评分或 Block ID。模型返回的论文身份、标签和评分不会覆盖原始数据。
- 可以直接使用字符串、对象或其数组。围栏、栏目大小写、顺序和空白不阻止使用。普通条目缺少有效的同栏来源时保留安全文字，清空证据关联并记录警告。Task 在编号显示遗漏或条数不足时补入未覆盖的原始任务。引用不全时无法可靠判断两段不同表述是否等价，补回可能出现重复。
- Base Model 和 Results 只接受来源选择。无有效选择时回退该栏，有部分有效选择时保留有效项。结果默认显示原结论和条件，实验数值、单位、基线等按需展开。原始基座条目可能包含模型名称之外的说明。
- 比较数字时兼容全角、千分位、小数及常见数量级，例如 8,000、8k 和 0.8 万。跳过常见型号中的数字，百分比与无量纲数分别处理。疑似新增数字、混合判断来源或明显的否定反转优先恢复所引原文，来源不明时恢复对应栏。无法可靠识别型号变更、单位错配、所有语义冲突或遗漏。不得将这些检查解读为事实准确率。
- 每篇按实际显示的正文计数，含回退内容，排除标题、Markdown 标记及折叠内容。全稿回退时沿用原报告长度。每次完成后保存完整技术记录与 `review.md`。若某篇完全回退，工作流仍会上传对照稿并以非零退出码提示核查。
- `complete_edit_rate` 表示无需修复或警告的编辑稿占比，`partial_recovery_rate` 含格式规范化、引用警告或局部恢复，`full_fallback_rate` 含整篇不可用或未执行而展示原稿的情况。三者均以计划篇数为分母。`usable_report_rate` 包括有正文的原稿回退。`risk_warnings`、`risk_actions` 汇总风险类型与处置。单篇 `validation.warnings`、`after`、`methods_share` 和 `attempts` 可用于定位差异。

[历史运行 48995350733](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48995350733) 的技术产物 16625283933 显示三篇均在 Base Model 处回退。UniWAVE 和 WE-Dream 出现引用错误，RoboWorld100 出现数字错误。没有保存失败的原始模型回答，不能据此推断新版能恢复多少原稿。离线 Mock 报告只验证处理流程。

## T3-C12 十二栏阅读稿

在 Paper L2 Model Comparison Experiment 中手动选择 `editor_polish_validation`。它沿用 C11 固定输入、模型、关闭思考、8192 Token 上限和三次主调用共享一次瞬时重试的预算。历史模式仍使用原来的模板和渲染规则。

[编辑器 V4 Prompt](../prompts/paper-l2-editor-v4.md) · [合成示例](examples/paper-l2-editor-v4.json)

- Difference 用一两句话说明最接近的方法与本质技术改变，目标 50–100 字符。Training Set 只要求主要来源和规模。Methods 的生成要求和事实风险检查均沿用 V3。篇幅不参与拒绝判定。
- 编辑请求、校验、栏目统计和默认正文均排除 Limitations，包括局部或整稿回退。展开 Stage 1 仍可查看完整原稿。新版实验的 `before` 按 Stage 1 的十二个对应栏目计数，`after` 按实际显示正文计数。
- Results 只选择来源 ID，按选择顺序默认显示至多五项。对照数值、单位、任务或基准、指标、条件和双方名称齐全时程序直接排版。若方法名缺失，只接受原结论开头明确出现的固定论文简称及其型号后缀。信息不足则保留原结论及条件，不推算缺失基线。多余条目折叠，技术记录仍保留所有选项。训练设置只自动隐藏逗号分隔且单独标明的数值超参数，混合叙述保留供核查。

### 历史展示回放

下载 [Run 48998294115](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48998294115) 的原始技术 ZIP（16627141766）和盲评 ZIP（16627176542），分别保存为 technical.zip 和 review.zip。在仓库根目录运行以下命令，输出目录须尚未创建。

```sh
python -m scripts.replay_l2_polish technical.zip review.zip /tmp/l2-polish
```

脚本核对两份 ZIP 的 SHA-256，并要求旧渲染器逐字节复现原 review.md。每篇输出包含新旧完整阅读稿及各栏字符数。下表比较历史 Stage 2 与同一份编辑数据的新版展示，计数排除标题、Markdown 标记和折叠内容。

| 论文 | 正文前 → 后 | Results 前 → 后 | 展示 / 已选 | Training Set 前 → 后 | Methods 前后相同 |
|---|---:|---:|---:|---:|---:|
| UniWAVE | 3276 → 2585 | 730 → 468 | 5 / 6 | 362 → 270 | 457 |
| RoboWorld100 | 2907 → 2525 | 823 → 727 | 4 / 4 | 119 → 119 | 496 |
| WE-Dream | 3397 → 2408 | 1383 → 649 | 5 / 10 | 336 → 336 | 453 |

回放不重新决定结果的重要性。三篇 Difference 分别保留旧稿的 615、432、102 字符。新的差异概括、训练数据取舍和结果排序需另行生成后人工评审。
