# Stage 1 全文分析容错 v1

`paper_l2_stage1` 是独立的单篇候选接口。沿用 `prepare_l2` 的 V3 全文、可信摘要、Prompt 与评分标准。原有 `validate_response`、`run_l2` 和历史实验入口继续使用严格模式。没有新增定时任务，也不写正式完成记录。

## 调用与信任边界

```python
from paper_l2_analysis import prepare_l2
from paper_l2_content import V3
from paper_l2_stage1 import parse_stage1

request = prepare_l2(document, target, protocol=V3, archive_abstract=abstract)
record = parse_stage1(request, final_answer)
```

离线解析不联网。调用前保留私有原始输入和最终回答，按 `response_sha256` 追溯。传入的 request 必须来自可信的 prepare_l2。解析器复核请求内身份、版本、全文输入哈希、解析元数据和 Block 清单，拒绝模型返回的冲突身份。不能从回答自行构造可信清单。

`run_candidate(request, client, profile, budget, secret)` 供下一阶段注入已有的 DashScope 客户端、北京 Flash 配置、RunBudget 和密钥。这个入口会实际请求模型。Stage 1 只接受 qwen3.8-flash 默认思考，输出上限 32768。Stage 2 同一模型关闭思考，使用 paper-l2-editor-v4，输出上限 8192。两阶段共享传入的预算及已有临时错误重试机制。格式错误不会触发补问。只有存在可供 V4 编辑的条目时才启动第二阶段。

整个返回值仅用于私有工作区。`private_raw_response` 保留供应商最终回答，可能含未检查的数据。不得把整个返回值写入日志或上传为公共产物。没有增加任何公共上传路径。模型请求失败时没有可用回答。Stage 2 的状态和调用记录单独放在 `stage2`，不改变 Stage 1 结论。

## 数据含义

模型执行用 `execution` 区分 received 和 failed。内容用 `content_status` 区分四类。

| 状态 | 含义 |
|---|---|
| complete | 原输出通过校验且内容完整 |
| repaired | 规范化后完整，记录修复路径与类型 |
| partial | 有可读条目，但存在缺失、信息损失、证据异常或复评问题。使用独立的 paper-l2-partial-v3-v1 标识 |
| unusable | 无可用分析条目、整体 JSON 不可解析或请求失败 |

- 保留原始与规范化后的结构诊断。允许 JSON 围栏、单对象与单元素数组、大小写和分隔符差异、额外字段、重复合法引用。冲突别名不择一猜测。重复 JSON 键或非有限数字仍拒绝。
- Results 仅接受可按十进制无损往返的纯数字字符串。带单位、区间或精度不足时保留结论文字，省略不可靠的数值。不会从其他结果反推。
- `source_indices` 按保留顺序记录原栏目的零基位置。仅保留当前文档存在的 Block ID。全无有效证据或无法判定必要判断来源的条目隔离在 `unverified`，不交编辑器。混合引用剔除无效项并降为部分可用。缺失栏目用 unknown 表示，模型明确提供且有效的缺失说明另行保留。
- `references_valid` 仅描述引用编号，`facts_verified` 为 null。编号存在不代表正文支持陈述。复评缺项、非法评分或排除判断冲突时整组复评停用，显示未知。原回答仍可私下查阅。不得用部分报告更新 L1、L3 或正式状态。

## 固定历史回放

使用两次运行的原始技术 ZIP，在仓库根目录运行以下命令。

```sh
python -m scripts.replay_stage1 48957829829 production.zip
python -m scripts.replay_stage1 48972016991 content.zip
```

脚本检查固定 SHA-256 并比较最终记录和检查点。两次检查点均与最终记录一致。

| Run | 技术 Artifact | 已通过 | 失败诊断 |
|---|---|---:|---|
| [48957829829](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48957829829) | 16610920504 | V2 25/30 | 3 篇缺 key_results.task，2 篇字段类型错误，其中 1 篇另有缺失声明冲突 |
| [48972016991](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48972016991) | 16616253017 | V3 10/12 | 两份 UniWAVE 回答分别在 reassessment 和 difference 条目出现额外字段 |

七份失败回答均未保存。两份 V3 诊断与可修复格式相符，无法判定额外字段内容，也无法测量真实恢复率。V2 仅核对记录，不转为 V3。十份有效 V3 从规范化报告移除程序生成字段后回放，规范化内容、身份及引用关联逐项一致，均能准备 V4 输入和渲染原稿。没有原始模型输出和完整 PaperDocument，回放仅使用已记录的引用集合检查往返一致性，不能独立复核引文存在性、事实或遗漏。
