# T3-C2 真实 L2 模型对照

在 **Paper L2 Model Comparison Experiment** 手动执行。工作流首次出现需要文件进入默认分支。默认参数为 `mode=smoke`、`max_cost_cny=30`、`max_output_tokens=6144`。使用仓库已有的 `DASHSCOPE_API_KEY`，只在对照步骤注入，该步骤不上传私有目录。先用 smoke 验证供应商接口、定价和上限，再人工决定是否运行 full。

| 模式 | 固定论文 | 主分析调用 | 有限重试池 | 生成请求硬上限 | 默认总输出 Token 上限 |
| --- | --- | ---: | ---: | ---: | ---: |
| `smoke` | `2612.11656v1`、`2612.09138v1` | 6 | 2 | 8 | 49,152 |
| `full` | T3-B2 原顺序的十篇 | 30 | 3 | 33 | 202,752 |

Smoke 选择依据来自此前真实解析诊断。长样本 Markdown 为 187,246 字节和 22 张表，普通样本为 82,200 字节和 6 张表。T3-B2 输出清单 SHA-256 已核验，字节数不能当作 Token 数。三个模型在同一 Job 中共用同一份解析字节、完整 L2 输入哈希、Prompt 和 Schema。任一固定文章解析缺失时整轮不发起生成请求。 [T3-B2 真实解析运行](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48929909336) · [十篇固定清单](paper-document-parser.md)

## 区域和模型配置

模型 ID 固定为 `qwen3.8-flash`、`qwen3.7-plus`、`qwen4-max`。北京区域沿用原仓库的 `https://dashscope.aliyuncs.com/compatible-mode/v1`，也支持配置新加坡 API `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`。按 API Key 所属地域选择地址。唯一一次目录请求校验三个精确模型 ID，实际生成仍可能因账号授权或功能组合被供应商拒绝。返回模型必须为请求 ID 或配置时核验的同系列快照，其他实际返回模型会停止新请求。

当前开发环境不能直连百炼的官方模型和计费页面。阿里云公开代码可旁证模型名称和部分调用方式，不能证明该 Secret 所属地域的权限、实时价格、上下文限制及 JSON／思考兼容性。因而没有写入猜测数值。人工运行前，请根据实际地域的模型文档及价格核验这三份配置。 [Flash](https://help.aliyun.com/zh/model-studio/qwen3-8-flash) · [Plus](https://help.aliyun.com/zh/model-studio/qwen3-7-plus) · [Max](https://help.aliyun.com/zh/model-studio/qwen4-max) · [JSON 输出](https://help.aliyun.com/zh/model-studio/qwen-structured-output) · [阿里云 Flash 调用示例](https://github.com/aliyun/iac-code/blob/8bd42a0b295bc47cff500a596009ca132617ffdc/scripts/ci/model_pool.py)

在仓库 Actions **Variables** 中创建 `L2_DASHSCOPE_PROFILE`，内容是下列结构的地域快照。它不包含密钥。示例中的 null 表示必须核实后填写，各模型分别填写真实上限、功能组合和价格。运行前检查 `thinking` 与 `stream` 组合是否支持 JSON Mode，且 `max_tokens` 对该组合是否覆盖全部计费输出。无法确认时保留未配置状态。

```json
{
  "region": "cn-beijing",
  "currency": "CNY",
  "verified_on": "YYYY-MM-DD",
  "models": {
    "qwen3.8-flash": {
      "context_tokens": null,
      "max_input_tokens": null,
      "max_output_tokens": null,
      "thinking": null,
      "stream": false,
      "json_mode": null,
      "output_cap_includes_reasoning": null,
      "capability_source": "https://help.aliyun.com/zh/model-studio/qwen3-8-flash",
      "pricing_source": "https://help.aliyun.com/zh/model-studio/models",
      "documented_snapshots": [],
      "pricing_tiers": [
        {"max_input_tokens": null, "input": null, "output": null, "cached_input": null}
      ]
    },
    "qwen3.7-plus": {},
    "qwen4-max": {}
  }
}
```

`thinking` 填 `off`、`on` 或 `default`。其中 `default` 省略供应商思考开关。`stream=true` 请求流式用量。读取最终回答和 usage，思考文本丢弃。仅供应商明确返回开关时才记录供应商报告的模式，可另外观察到思考内容或思考 Token。温度沿用提供方默认值。API 使用 JSON Mode，本地仍完整校验既有 Schema、ID、输入哈希与 Block ID；无工具或搜索调用，格式错误不重试。

## 费用预算与失败处理

所有价格填 **人民币/百万 Token**。按最大输入 Token 从小到大列出区域各档价格，直到覆盖文档公布的最大输入上限。价表要涵盖选定调用配置的计费线，未知缓存读价填 null，此时估算不计折扣。供应商用量缺失保持 null，预算账本继续保留相应的费用和输出预留。估算会区分已知用量与未知尝试，费用以提供方账单为准。

发送前先用完整消息的 UTF-8 大小做保守上下文预筛，失败时不裁剪。费用以已验证的模型输入上限及请求输出上限按区域阶梯价预留，并计入整个有限重试池。若官方资料同时保证该模型的 Token 字节上界与消息 framing 的最大 Token 数，可在对应条目增加 `"byte_token_upper_bound":{"framing_tokens":整数,"source":"官方文档链接"}`，按完整消息字节加已核验开销预留。缺少这些证明时，使用完整的模型输入上限，即使实际账单可能显著更低。保留所有主分析请求并给潜在重试按最贵的单请求预留。超过预算的轮次在任何生成前拒绝。

预留计算可在 `experiment_summary.json` 检查。单次费用上界为适用价档中最大的 `(输入上界 × 输入单价 + 输出上限 × 输出单价) / 1,000,000`。总上界为所有主分析之和，加上重试池乘以最大单次上界。例如只有在实际地域价格填入后，才能判断 30 元是否覆盖默认 30 次 full 调用和 3 次潜在重试。开发阶段未取得该账号的实际价格，当前没有可报告的真实金额。

仅明确的临时 HTTP 服务错误和可识别的限流允许每篇每模型最多重试一次，遵守可用的短 `Retry-After`。认证失败、返回其他模型或用量越过已核验上界会停止新增调用。连接错误、读超时、已开始流式响应后的异常、截断及格式问题不重试。SDK 自动重试和自动重定向关闭。运行用同一 arXiv 流水线的并发锁和保守访问策略，Job 总上限 115 分钟。

## 产物与评审

- `experiment_summary.json` 保存区域及模型能力声明、价格依据、预算、原始和解析输入哈希。每次 API 尝试的模型 ID、Token、延迟、结束原因及估算写入 `l2_results.json`。原始失败响应及思考文本不公开。
- `model_metrics.json` 区分 HTTP 成功率、实际收到最终输出的首次 Schema 通过率、全量计划分母、完整校验通过率、可识别引用、耗时、已知 Token 和估算费用。摘要评分分布及变化只统计可公开的有效结果。
- `reassessment_comparison.json` 和 `l3_selection_comparison.json` 分模型记录 R/T 复评及动态 L3 名单。阶段结果只进入各模型的独立临时状态，与生产 `l2_completed` 及 L3 名额无关。
- `review.md` 独立上传为盲评 Artifact。按论文以 M1、M2、M3 展示生成分析。仅在评审结束后查阅独立 Artifact 中的 `model_mapping.json`。技术 Artifact 含实际模型标识，匿名是评审流程约定，同一仓库的可读权限并未分隔。
- 公共产物不含原始 HTML、PDF、完整 Markdown、PaperDocument、API 请求或密钥。发现与私有正文连续大段逐字重合的输出时暂缓公开。该检查处理连续文本重合，无法替代人工版权或语义复核。

人工评分为核心方法 30%、训练及实验事实 25%、信息密度与阅读体验 20%、科研启发 15%、R/T 合理性 10%。Block ID 有效率只衡量引用存在性，不使用额外模型裁判。真实运行、计费用量及科研分析质量仍待人工验证。
