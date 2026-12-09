# 论文初筛与实验

正式日报保留 Qwen 3.7 Flash、每批 40 篇及 8 分推荐阈值。每篇输入发送 `index`、`title` 和 `abstract`。编号从 1 开始，每次拆批后重新分配。模型返回 `{"papers": [{"index": 1, "score": 9, "reason": "中文理由", "title_zh": "中文标题"}]}`。达到推荐阈值时必须填写中文标题。每批必须覆盖所有输入编号，真实 arXiv ID、英文标题和公告日期均从本地输入取得。

`filter_papers(papers, client, config)` 接受含 `id`、`title`、`abstract` 及 `announcement_date` 的论文列表和 OpenAI 兼容客户端，返回可序列化的运行对象。`load_candidates(path)` 读取采集存档的 `papers`，保留新公告、交叉公告及官方列表补采记录，过滤修订公告，并按基础 ID 去重。

## 实验命令

实验以存档为输入。下列命令使用配置的 `DASHSCOPE_API_KEY` 调用模型，并将结果写入新文件。实验入口不访问 arXiv，也不接入正式交付流程。

```sh
python -m paper_filter \
  --input data/arxiv/2026-12-08.json \
  --model qwen3.7-flash --batch-size 10 \
  --recommendation-threshold 8 --max-retries 2 \
  --output /tmp/filter-test.json
```

仅对支持此参数的模型显式传入 `--temperature`，省略时使用提供方默认值。成功落盘后，若仍有未完成评价的论文，命令以状态码 1 退出。原有实验输出文件会保留。

## 存档与统计

正式日报将评分存档写入 `data/paper-filter/<run_id>.json`，沿用工作流现有的 Git 持久化步骤。每次运行有独立 ID，记录全部分数、理由、失败原因、模型、Prompt 版本、时间、配置、请求次数和重试统计。失败记录的 `score` 是 `null`。用量字段中的 `total` 仅在该指标覆盖本轮全部请求时填写，`reported_total` 和 `reported_requests` 保留服务端实际返回的部分数据。思考 Token 可能已计入输出 Token。

[完整评分 JSON 示例](paper-filter-example.json) 由四篇合成论文和 Mock 模型生成，展示 3 分、7 分、9 分与失败状态，及批次拆分和未知用量。

## 重试与交付

单个批次尝试最多 `1 + max_retries` 次。输出持续无效时二分并重试，直到单篇。仅请求失败时，在有限重试后直接记录失败，避免服务故障时触发整棵拆批树。一个含 N 篇论文的原始批次最多产生 `(2N - 1) × (1 + max_retries)` 次请求，SDK 自动重试已关闭。大量无效输出仍可能显著增加耗时。

飞书确认成功后，仅合并成功评价的 ID 到正式交付状态，包括低分论文。失败论文可在三公告日窗口内补筛。飞书成功后 Git 推送失败仍可能导致重推。若工作流在提交步骤前失败，本地运行 JSON 可能未进入仓库。

## 验证

```sh
python -m unittest discover -s tests -v
git diff --check
```

16 项测试通过，含 Task 001 原有 8 项。真实的 2026-12-08 存档解析出 263 篇唯一候选。用 Mock 客户端按每批 10 篇运行实验，完成全部 263 篇评价，共 27 次模拟请求，原交付文件的哈希保持一致。模型用量为未知。本轮验证未调用真实 LLM，也未发送飞书或发布网页。

编号校验约束模型响应的结构。模型仍可能把对某篇论文的判断写到另一编号上，跨运行评分也可能变化。本阶段未测量真实模型的质量、耗时或 Token 消耗。
