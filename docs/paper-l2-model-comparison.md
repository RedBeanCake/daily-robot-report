# T3-C2 真实 L2 模型对照

在 **Paper L2 Model Comparison Experiment** 手动执行。工作流首次出现需要文件进入默认分支。默认参数为 `mode=smoke`、`max_cost_cny=30`、`max_output_tokens=32768`。使用仓库已有的 `DASHSCOPE_API_KEY`，只在对照步骤注入，该步骤不上传私有目录。先用 smoke 验证供应商接口、定价和上限，再人工决定是否运行 full。

| 模式 | 固定论文 | 主分析调用 | 有限重试池 | 生成请求硬上限 | 默认总输出 Token 上限 |
| --- | --- | ---: | ---: | ---: | ---: |
| `smoke` | `2612.11656v1`、`2612.09138v1` | 6 | 2 | 8 | 262,144 |
| `full` | T3-B2 原顺序的十篇 | 30 | 3 | 33 | 1,081,344 |

Smoke 选择依据来自此前真实解析诊断。长样本 Markdown 为 187,246 字节和 22 张表，普通样本为 82,200 字节和 6 张表。T3-B2 输出清单 SHA-256 已核验，字节数不能当作 Token 数。三个模型在同一 Job 中共用同一份解析字节、完整 L2 输入哈希、Prompt 和 Schema。任一固定文章解析缺失时整轮不发起生成请求。 [T3-B2 真实解析运行](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48929909336) · [十篇固定清单](paper-document-parser.md)

## 区域和模型配置

模型 ID 固定为 `qwen3.8-flash`、`qwen3.7-plus`、`qwen4-max`。北京区域沿用原仓库的 `https://dashscope.aliyuncs.com/compatible-mode/v1`，也支持配置新加坡 API `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`。按 API Key 所属地域选择地址。唯一一次目录请求校验三个精确模型 ID，实际生成仍可能因账号授权或功能组合被供应商拒绝。返回模型必须为请求 ID 或配置时核验的同系列快照，其他实际返回模型会停止新请求。

默认读取仓库的北京配置，无需新增 Actions 变量。价格取自本轮提供的已核验官方参考费率，单位为人民币/百万 Token。当前开发环境仍无法直连源页复核模型上下文、流式 JSON 和思考兼容性，配置保留未知上限，思考模式由提供方默认决定。默认发起流式 JSON Mode 请求，参数不兼容时记录失败。 [北京配置](../configs/dashscope-l2-cn-beijing.json) · [Flash](https://help.aliyun.com/zh/model-studio/qwen3-8-flash) · [Plus](https://help.aliyun.com/zh/model-studio/qwen3-7-plus) · [Max](https://help.aliyun.com/zh/model-studio/qwen4-max) · [Chat Completions 参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)

| 模型 | 输入价 | 输出价 |
| --- | ---: | ---: |
| `qwen3.8-flash` | 0.8 | 2.7 |
| `qwen3.7-plus` · 输入不超过 256K | 2 | 8 |
| `qwen3.7-plus` · 输入超过 256K | 6 | 24 |
| `qwen4-max` | 10 | 30 |

由于未复核到文档的 K 单位说明，默认将 Plus 的高档计价边界保守设为超过 256,000 Token。若地域、费率或已确认的能力不同，复制北京配置并用 Actions 变量 `L2_DASHSCOPE_PROFILE` 提供完整覆盖。其他地域须使用其自身费率。模型的 `context_tokens`、`max_input_tokens`、`max_output_tokens` 可选，已确认时才填。最后价格档的 `max_input_tokens: null` 表示该参考价无进一步档位，并不指定模型上下文。

每次请求仅使用百炼 Chat Completions 的 `max_completion_tokens` 控制思考与答案的合计上限。模型配置可选 `thinking=off|on|default` 及 `stream=true|false`，默认思考模式不发送开关。仅供应商返回开关时记录报告模式，另记录是否观察到思考 Token 或思考内容。消费最终回答和 usage，丢弃思考文本。温度沿用提供方默认值。API 使用 JSON Mode，本地仍完整校验既有 Schema、ID、输入哈希与 Block ID。无工具或搜索调用，格式错误不重试。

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

每次请求前重新检查剩余预算。收到 usage 后按实际报告的输入和输出 Token 及对应价档更新账本。缺少 usage 时保留该次预留，缓存用量或读价未知时不计折扣，未知值保留为 null。单次费用高于估算时，以实际报告用量更新账本。账本达到预算，或剩余预算不足以覆盖下一次估算时，停止发送后续请求。服务用量只能在调用后获知，触发停止的那次请求可能使总估算费用超过设置金额。

仅明确的临时 HTTP 服务错误和可识别的限流允许每篇每模型最多重试一次，遵守可用的短 `Retry-After`。认证失败、返回其他模型、实际用量无法计价或超过请求输出上限时停止新增调用。连接错误、读超时、已开始流式响应后的异常、截断及格式问题不重试。SDK 自动重试和自动重定向关闭。运行用同一 arXiv 流水线的并发锁和保守访问策略，Job 总上限 115 分钟。

## 产物与评审

- `experiment_summary.json` 保存区域及模型能力声明、价格依据、预算、原始和解析输入哈希。每次 API 尝试的模型 ID、Token、延迟、结束原因及估算写入 `l2_results.json`。原始失败响应及思考文本不公开。
- `model_metrics.json` 区分 HTTP 成功率、实际收到最终输出的原始 Schema 通过率、全量计划分母、规范化后的完整校验通过率、`kind` 修正次数、可识别引用、耗时、已知 Token 和估算费用。摘要评分分布及变化只统计可公开的有效结果。
- `reassessment_comparison.json` 和 `l3_selection_comparison.json` 分模型记录 R/T 复评及动态 L3 名单。阶段结果只进入各模型的独立临时状态，与生产 `l2_completed` 及 L3 名额无关。
- `review.md` 独立上传为盲评 Artifact。按论文以 M1、M2、M3 展示生成分析。仅在评审结束后查阅独立 Artifact 中的 `model_mapping.json`。技术 Artifact 含实际模型标识，匿名是评审流程约定，同一仓库的可读权限并未分隔。
- 公共产物不含原始 HTML、PDF、完整 Markdown、PaperDocument、API 请求或密钥。发现与私有正文连续大段逐字重合的输出时暂缓公开。该检查处理连续文本重合，无法替代人工版权或语义复核。

三个模型的最终回答先按原始 JSON 和 Schema 校验。只有 Schema 对当前位置的 `kind` 指定了唯一的 `Fact`、`Analysis` 或 `Recommendation`，且已有值为错误字符串时，才替换该标签，然后重新进行完整校验。缺失标签、非字符串、引用和其他内容错误仍会失败。每条 `l2_results.json` 结果记录修正次数、路径和前后值。公开统计中的敏感或原文重合值仍受产物过滤约束。原始通过率继续读取修正前的回答，不需要模型再调用一次。

人工评分为核心方法 30%、训练及实验事实 25%、信息密度与阅读体验 20%、科研启发 15%、R/T 合理性 10%。Block ID 有效率只衡量引用存在性，不使用额外模型裁判。真实运行、计费用量及科研分析质量仍待人工验证。
