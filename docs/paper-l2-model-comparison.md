# T3-C2 真实 L2 模型对照

在 **Paper L2 Model Comparison Experiment** 手动执行。默认参数为 `mode=smoke`、`max_cost_cny=30`、`max_output_tokens=auto`、`concurrency_per_model=auto`。输出上限自动取 32768，`editor_budget_validation` 和 `editor_resilient_validation` 取 8192。每个模型使用独立队列。`auto` 在 `concise_comparison` 下为每模型 1 路，其他对照模式下为每模型 2 路，允许 1–3 路。在 `production_validation` 模式下为 Flash 6 路，允许 1–6 路。CLI 对应 `--concurrency-per-model`。使用仓库已有的 `DASHSCOPE_API_KEY`，只在模型分析步骤注入，该步骤的上传路径仅限公开报告。

| 模式 | 固定论文 | 主分析调用 | 有限重试池 | 生成请求硬上限 | 默认总输出 Token 上限 |
| --- | --- | ---: | ---: | ---: | ---: |
| `smoke` | `2612.11656v1`、`2612.09138v1` | 6 | 2 | 8 | 262,144 |
| `full` | T3-B2 原顺序的十篇 | 30 | 3 | 33 | 1,081,344 |
| `regression` | `2612.11656v1`、`2612.10741v1`、`2612.09794v1`，按原计划顺序 | 9 | 3 | 12 | 393,216 |
| `production_validation` | F1-A0 原定每日 L2 计划的全部 30 篇，按原顺序 | 30 | 3 | 33 | 1,081,344 |
| `final_selection` | UniWAVE `2612.11656v1`、RoboWorld100 `2612.11069v1`、WE-Dream `2612.10741v1`，按原计划顺序 | 12 | 3 | 15 | 491,520 |
| `content_validation` | 与 `final_selection` 相同，使用 V3 阅读报告协议 | 12 | 3 | 15 | 491,520 |
| `concise_validation` | UniWAVE `2612.11656v1`，V3 精简版，仅 Flash | 1 | 1 | 2 | 65,536 |
| `concise_comparison` | UniWAVE `2612.11656v1`，V3 精简版，DeepSeek、GLM、Kimi | 3 | 1 | 4 | 131,072 |
| `editor_validation` | [三份历史 V3 分析的独立科研编辑](paper-l2-editor.md)，仅 Flash | 3 | 1 | 4 | 131,072 |
| `editor_budget_validation` | 同三份历史分析，Flash 关闭思考，编辑器 V2 | 3 | 1 | 4 | 32,768 |
| `editor_resilient_validation` | 同三份历史分析，Flash 关闭思考，编辑器 V3 局部恢复 | 3 | 1 | 4 | 32,768 |

Smoke 选择依据来自此前真实解析诊断。长样本 Markdown 为 187,246 字节和 22 张表，普通样本为 82,200 字节和 6 张表。T3-B2 输出清单 SHA-256 已核验，字节数不能当作 Token 数。三个模型在同一 Job 中共用同一份解析字节、完整 L2 输入哈希、Prompt 和 Schema。任一固定文章解析缺失时整轮不发起生成请求。 [T3-B2 真实解析运行](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48929909336) · [十篇固定清单](paper-document-parser.md)

`regression` 用于核对 V2 输出协议。历史 Full 中，WE-Dream 和 Navigation 各有三次校验失败，UniWAVE 三次全部通过。实验使用这三个版本原有的全文输入，模型和推理参数与其他模式相同。 [历史 Full 结果](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48948281554) · [V2 协议与校验](paper-l2-analysis.md)

`production_validation` 复用同一份固定归档和调度参数，使用完整 30 篇计划。只向 `qwen3.8-flash` 发出生成请求，费用预检、模型目录核验和统计均只考虑 Flash。默认仍使用 Schema V2、供应商默认思考模式、32,768 输出 Token 上限及 ¥30 预算。全文阶段沿用单连接及 arXiv 至少 15 秒请求间隔，模型并发从获取和解析完成后开始。任一固定样本缺少合格解析时，该模式也会在模型调用前停止并记录原因。

## 最终模型选型

手动选择 `mode=final_selection`、`concurrency_per_model=auto`。四个模型按固定计划并行运行，默认每个模型 2 路，共 8 路。四模型共用当次解析的完整输入、Schema V2 与 Prompt。默认输出额度为 32,768，默认费用预算为 ¥30。该模式固定使用北京地域，读取仓库内独立费率配置。若提供 `L2_DASHSCOPE_PROFILE` 覆盖配置，须包含全部四个精确模型 ID 和北京地域费率。 [北京最终选型配置](../configs/dashscope-l2-final-selection-cn-beijing.json)

| 北京模型 ID | 上下文 / 最大输出 Token | 文档默认推理强度 | 输入 / 输出 / 缓存命中，¥/百万 Token |
| --- | ---: | --- | ---: |
| `qwen3.8-flash` | 1,000,000 / 131,072 | `xhigh` | 0.8 / 2.7 / 0.1 |
| `deepseek-v4.1-flash-1017` | 1,000,000 / 393,216 | `high`，默认开启 | 忙时 2 / 8 / 0.04，闲时 1 / 4 / 0.02 |
| `glm-5.4` | 1,048,576 / 131,072 | `max`，目录记录为开启 | 8 / 28 / 2 |
| `kimi-k3.1-pro` | 1,048,576 / 1,048,576 | `max`，默认开启 | 13 / 68 / 1.3 |

四模型通过 OpenAI 兼容 Chat Completions 请求 `response_format.type=json_object` 和 `max_completion_tokens`，结合本地 Schema V2 完整校验。采样、思考开关和推理强度由服务端默认决定。GLM 模型省略不支持的 `enable_search`，其余显式关闭联网。Kimi 使用百炼托管的 `kimi-k3.1-pro` ID。归档区分文档默认配置、实际发出的参数和 API 观察到的思考状态。没有观察到思考证据时标记 `unknown`。模型思考文本不进入报告。

本次开发环境访问百炼帮助站返回 403。参数及费率与固定公开文档快照、北京区目录记录交叉核对。较早 Chat Completions 参数快照没有按名称列出新发布的 `glm-5.4`。它的 JSON Object 与总输出参数组合仍需以该账号实际运行确认。工作流在生成前用现有密钥查一次模型目录，检查四个精确 ID，缺少任一 ID 时停止。目录只验证该密钥能查询到的模型，单模型生成授权和账号限额以实际 API 响应为准。 [Chat Completions](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions) · [结构化输出](https://help.aliyun.com/zh/model-studio/qwen-structured-output) · [百炼计费](https://help.aliyun.com/zh/model-studio/model-pricing) · [固定官方文档快照](https://github.com/chujianyun/skills/tree/568075a4f515b87d26af65729ca54d8188d07dfe/skills/qianwenai-wiki/references/docs) · [GLM 北京区目录记录](https://github.com/anomalyco/models.dev/blob/684c6c62f511b68b4af3f65ce3f0d37503f84a64/providers/alibaba-cn/models/glm-5.4.toml)

DeepSeek 在北京时间 08:00–22:00 为忙时。预检、请求预留和共享账本结算使用忙时单价。报告根据请求开始、结束时间和实际返回的 Token 另外估算适用费率。跨越忙闲时边界时标记 `beijing_boundary_unknown`，适用费用保留为 `null`，账本仍按忙时结算。估算以公开按量费率为基础，实际扣费由百炼账单确认。对照中的模型化名为 `M1`–`M4`，以独立映射文件揭晓。 [DeepSeek 模型与费率](https://help.aliyun.com/zh/model-studio/deepseek-v4-1-flash) · [费率快照](https://github.com/chujianyun/skills/blob/568075a4f515b87d26af65729ca54d8188d07dfe/skills/qianwenai-wiki/references/docs/models/deepseek-v4-1-flash.md) · [Kimi API](https://help.aliyun.com/zh/model-studio/kimi-api)

## V3 内容验证

在同一手动工作流选择 `mode=content_validation`，并使用 `concurrency_per_model=auto`、`max_output_tokens=32768`、`max_cost_cny=30`。本模式沿用最终选型的论文、全文投影、四模型北京区配置、默认思考模式及调用控制。单次请求额外附上校验过的归档摘要以生成中文译文。输入哈希反映这一变化。 `final_selection` 仍使用 V2，可作为对照。 [阅读报告协议](paper-l2-analysis.md)

- 盲评、技术结果和模型映射保存在各自的 Artifact 中。V3 的盲评稿显示四个阅读模块，折叠译文、复评和逐条 Block ID 引用，并提醒读者以原文核对语义和数值。
- 每篇公开的有效结果保存 `content_lengths`。长度按 Unicode 字符计，涵盖生成的文本和数值。阅读正文为 13 栏及缺失原因的合计，完整报告还含标签、摘要译文、复评内容。Methods 占比同时按正文及完整报告计算。程序生成的标题、格式和 Block ID 不计入长度。
- `content_metrics` 汇总各栏目长度及占比、可公开的长度样本数、已通过校验结果的缺失栏目和可选实验元数据，以及校验中缺失的必填字段。各请求仍记录输入、输出及思考 Token，原始 Schema 和核心内容完整率继续按收到的答案统计。实验结果可供人工核对可读性、技术区别及翻译忠实程度。
- `section_coverage` 对 13 个栏目分别统计有内容、已说明缺失及未知的报告数，实际覆盖率以有内容的报告数除以通过完整校验的报告数。`missing_sections_by_status` 保留具体的缺失状态。`task_io` 以通过完整校验的 Task 条目为分母，分别统计输入、输出及两者齐全的数量和比例。省略或填 `null` 的输入输出计为未填写，适用性由人工评审判断。

## 单篇精简版验证

手动选择 `mode=concise_validation`，其余参数保持默认。复用北京区 `content_validation` 的 `qwen3.8-flash` 配置、默认思考模式、全文和可信摘要。只安排一次主分析，符合既有限制的瞬时 API 故障最多重试一次。格式失败不重试。通过校验和公开检查的完整结果在 `l2_results.json`，阅读稿在独立的 `review.md`。只有一个候选模型，匿名编号不能隐藏其身份。

`content_lengths.visible_section_characters` 记录 13 栏默认可读的文字长度，含连接词、来源提示和缺失说明。合计为 `visible_body_characters`，排除标题、Markdown 标记、条目分隔符、摘要、实验明细、证据和评分理由。按渲染前 Unicode 字符计，未扣除匿名替换或空白合并造成的差异。`methods_characters` 除以可见正文长度得到 `methods_share_of_visible_body`。原 `reading_body_characters` 仍计入结构化实验字段。旧 V3 的长度统计可由公开结果重新计算。

[历史 V3 运行](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48972016991) 的技术产物 `16616253017` 经 SHA-256 校验后离线回放。12 条记录中 10 份有公开分析，2 条保留缺失提示。10 份报告的 Block ID 序列保持一致。旧输出换用新展示后平均可见正文 5916.4 字符，Methods 平均 1431.6 字符。此数据仅作旧版基线，精简版生成效果待实测。

## 精简版多模型对照

手动选择 `mode=concise_comparison`，其余参数使用默认值。北京区的 `deepseek-v4.1-flash-1017`、`glm-5.4`、`kimi-k3.1-pro` 并行读取同一份 UniWAVE 全文和归档摘要，每个模型一次主分析。三者共用一次瞬时故障重试。输出上限固定为 32768，保留原模型配置、费用预检及校验策略。

[Flash 历史对照](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48983555140/attempts/2) 取自技术产物 `16621256725`，ZIP SHA-256 为 `d6fe23a87424156a25fc0e02ea9ffa6e624604a9b0d583019d88d5d553bb0ed1`。已核验的指标快照保存在 `experiment_summary.json` 的 `historical_control`，与本轮三份匿名评审、调用统计及费用分开。无需再次请求 Flash 或在线下载历史产物。若本轮输入或实际系统消息哈希与历史记录不同，预检返回 `flash_baseline_mismatch`，不发送模型请求。

历史报告通过 Schema 校验，覆盖 13 栏，三个 Task 均有输入输出。默认可见正文 4701 字符，其中 Methods 1055 字符（22.44%），其余十二栏共 3646 字符。新报告的 `content_lengths.other_sections_characters` 和 `content_metrics.mean_other_sections_characters` 使用相同的可见正文口径。通过校验和公开检查的结果保留完整内容。历史延迟及缓存命中情况受运行时间和服务状态影响，单篇样本无法衡量总体稳定性。

## 区域和模型配置

Smoke、Regression 和 Full 使用 `qwen3.8-flash`、`qwen3.7-plus`、`qwen4-max`。北京区域沿用原仓库的 `https://dashscope.aliyuncs.com/compatible-mode/v1`，也支持配置新加坡 API `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`。按 API Key 所属地域选择地址。一次目录请求核验本模式实际参与的精确模型 ID，生成仍可能因账号授权或功能组合被供应商拒绝。返回模型必须为请求 ID 或配置时核验的同系列快照，其他实际返回模型会停止新请求。运行生产验证时可复用现有三模型价格配置，也可仅提供 Flash 配置。

默认读取仓库的北京配置，无需新增 Actions 变量。价格取自本轮提供的已核验官方参考费率，单位为人民币/百万 Token。当前开发环境仍无法直连源页复核模型上下文、流式 JSON 和思考兼容性，配置保留未知上限，思考模式由提供方默认决定。默认发起流式 JSON Mode 请求，参数不兼容时记录失败。 [北京配置](../configs/dashscope-l2-cn-beijing.json) · [Flash](https://help.aliyun.com/zh/model-studio/qwen3-8-flash) · [Plus](https://help.aliyun.com/zh/model-studio/qwen3-7-plus) · [Max](https://help.aliyun.com/zh/model-studio/qwen4-max) · [Chat Completions 参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)

| 模型 | 输入价 | 输出价 |
| --- | ---: | ---: |
| `qwen3.8-flash` | 0.8 | 2.7 |
| `qwen3.7-plus` · 输入不超过 256K | 2 | 8 |
| `qwen3.7-plus` · 输入超过 256K | 6 | 24 |
| `qwen4-max` | 10 | 30 |

由于未复核到文档的 K 单位说明，默认将 Plus 的高档计价边界保守设为超过 256,000 Token。若地域、费率或已确认的能力不同，复制北京配置并用 Actions 变量 `L2_DASHSCOPE_PROFILE` 提供完整覆盖。其他地域须使用其自身费率。模型的 `context_tokens`、`max_input_tokens`、`max_output_tokens` 可选，已确认时才填。最后价格档的 `max_input_tokens: null` 表示该参考价无进一步档位，并不指定模型上下文。

每次请求仅使用百炼 Chat Completions 的 `max_completion_tokens` 控制思考与答案的合计上限。模型配置可选 `thinking=off|on|default` 及 `stream=true|false`，默认思考模式省略开关。仅供应商返回开关或推理强度时记录对应值，另记录是否观察到思考 Token 或思考内容。消费最终回答和 usage，丢弃思考文本。温度沿用提供方默认值。API 使用 JSON Mode，本地仍完整校验既有 Schema、ID、输入哈希与 Block ID。无工具或搜索调用，格式错误不重试。

### 32,768 Token 默认值

上次 Smoke 共收到六次 API 响应。五次以 `length` 结束，其中 Flash 的两次用完 6,144 个思考 Token。另一次正常结束，但缺少 Schema 必填字段。提高输出额度针对截断，完整校验继续执行。 [Smoke 运行 48940491734](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48940491734)

| 模型 | 公开参考输出额度 | 依据 |
| --- | ---: | --- |
| `qwen3.8-flash` | 128,000 | 阿里云 iac-code 的模型客户端配置。 [源码](https://github.com/aliyun/iac-code/blob/8bd42a0b295bc47cff500a596009ca132617ffdc/src/iac_code/services/context_manager.py#L108-L124) |
| `qwen3.7-plus` | 131,072 | models.dev 转录 Model Studio 国际站目录的思考与非思考输出上限。 [目录记录](https://github.com/anomalyco/models.dev/blob/7d8b4ab993ac610a33f011a721fc11622c7ec76d/models/alibaba/qwen3.7-plus.toml#L1-L4) |
| `qwen4-max` | 262,144（思考），131,072（非思考） | Qwen Code 的接入文档，口径是思考和回答的合计。 [接入文档](https://github.com/QwenLM/qwen-code/blob/fc3ef484f6629d95d95a77fc7ea52e3d2a66f738/docs/design/2026-11-16-qwen4-max-integration.md#L19-L31) |

实验共同上限为 32,768。客户端配置和国际站目录可供对照，北京账号的实际上限仍未通过生成请求确认。若地域配置已知某个模型有更低的输出上限，预检会拒绝该请求额度。

## 费用预算与失败处理

预检优先采用相同请求指纹的已知提供方 Token 数。可选配置 `known_input_tokens`，以每次尝试报告中的 `request_sha256` 为键，值为同地域、同模型版本、同一请求由供应商返回的 `input_tokens`。指纹涵盖完整消息与模型参数，参数变化后会回退估算。默认不额外调用计数服务。

无可靠计数时，用完整规范化 JSON 请求的 UTF-8 字节数 × 1.1，再加 1,024 Token 余量，作为输入 Token 的保守估算。结合输出上限及请求对应的阶梯价逐篇估算。预检比较主分析估算和预算，含重试池的估算另行展示。**该估算不构成费用硬上界。** 已知上下文限制时一并按完整请求预筛，失败时保留原输入。

三个模型共用费用、请求次数、重试次数及输出 Token 账本。每次请求在同一个锁内检查并预留预算。有尚未结算的预留时，预算不足的请求先等待结算。收到 usage 后按实际报告的输入和输出 Token 及对应价档更新账本。缺少 usage 时保留该次预留，缓存用量或读价未知时不计折扣，未知值保留为 null。达到停止条件后停止发起新请求，已在途请求正常结束并计入统计。若实际 usage 高于预留，多个在途请求结算后可能使总估算费用超过设置金额。

仅明确的临时 HTTP 服务错误和可识别的限流允许每篇每模型最多重试一次。三个模型共享退避窗口，重试请求一次只发出一个。支持秒数和 HTTP 日期格式的 `Retry-After`，无法识别或要求等待超过 30 秒时停止新增调用。认证失败、返回其他模型、实际用量无法计价或超过请求输出上限时也停止新增调用。连接错误、读超时、已开始流式响应后的异常、截断及格式问题不重试。SDK 自动重试和自动重定向关闭。运行沿用 arXiv 流水线的并发锁及访问策略。全文获取步骤上限维持 30 分钟，模型分析步骤上限为 120 分钟，Job 总上限为 150 分钟。

## 产物与评审

- `experiment_summary.json` 保存区域及模型能力声明、价格依据、预算、原始和解析输入哈希。每次 API 尝试的模型 ID、Token、延迟、结束原因及估算写入 `l2_results.json`。原始失败响应及思考文本不公开。
- `experiment_checkpoint.json` 在每项分析结束后原子更新，合并保存同一批结果及对应统计。任务标记为 `completed`、`failed`、`not_executed` 或 `running`，输出保持原定论文和模型顺序。Actions 每项结束后记录进度、模型、论文 ID、校验状态、耗时、Token 和估算费用。步骤出错或超时后仍尝试上传最近一次快照。Runner 被强制终止或 Job 达到上限时，上传可能无法执行。
- `model_metrics.json` 按模型记录原始 JSON 解析率、原始 Schema 通过率、规范化后完整通过率、核心内容完整率、Block ID 有效率和各类约束失败次数。`experiment_summary.json` 含全模型汇总。通过率以收到的答案为分母，另保留以计划数为分母的 Schema 通过率。核心内容完整率也检查空栏目是否提供了缺失依据，因此已通过校验但含 `unknown` 的结果可能计为不完整。引用通过率的分母为实际提交的引用项。
- `unknown_sections` 按栏目统计通过完整校验的结果中的 `unknown`，同时给出计数分母。`failures` 汇总失败分析、未执行分析和请求失败。模型统计记录实际报告的 Token、请求耗时和按费率估算的费用，实验摘要另记录全文获取、解析和模型分析的耗时。
- `reassessment_comparison.json`、`l3_selection_comparison.json` 和盲评稿仅在所有任务都已完成或失败后生成。未完整运行的快照以 `comparison_complete: false` 标记。有效结果只进入各模型的独立临时状态，与生产 `l2_completed` 及 L3 名额无关。
- `review.md` 独立上传为盲评 Artifact。按论文及参与模型的化名展示生成分析。仅在评审结束后查阅独立 Artifact 中的 `model_mapping.json`。技术 Artifact 含实际模型标识，匿名是评审流程约定，同一仓库的可读权限并未分隔。
- 生产规模验证的 `l2_results.json` 按固定顺序保存 30 条任务记录，`review.md` 和 `l3_selection_comparison.json` 只使用 Flash 对应的 `M1`。L3 继续从完整校验且可公开的有效分析动态选拔，最多 5 篇。该验证在实验目录执行，生产分析状态及每日调度不受影响。
- 公共产物不含原始 HTML、PDF、完整 Markdown、PaperDocument、API 请求或密钥。发现与私有正文连续大段逐字重合的输出时暂缓公开。该检查处理连续文本重合，无法替代人工版权或语义复核。

三个模型使用同一 V2 校验和适配器。`l2_results.json` 的 `first_output.errors` 记录安全的字段路径、约束及缺失字段名。诊断只使用 Schema 字段名和数组下标，不保存模型自造的键、原始值或失败响应。V1 历史产物中的 `kind` 修正统计仍按原有语义读取。

人工评分为核心方法 30%、训练及实验事实 25%、信息密度与阅读体验 20%、科研启发 15%、R/T 合理性 10%。Block ID 有效率只衡量引用存在性，不使用额外模型裁判。真实运行、计费用量及科研分析质量仍待人工验证。
