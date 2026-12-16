# 外部正文速览和论文库预览

接续 [外部发现](paper-discovery.md)。这里没有新增定时任务、通知、发布动作或自动付费入口。使用已有的 L2 Python 环境，在仓库根目录操作。

## 只读预览

```sh
python scripts/prepare_ohana.py /tmp/reader4
python -m paper_external --site /tmp/reader4 --state /tmp/ohana-discovery/discovery.json --private /tmp/ohana-private
python -m http.server 8654 --bind 127.0.0.1 --directory /tmp/reader4
```

使用全新的打包目录，避免残留旧切片。只在此目录写入外部索引，不要把 discovery.json、briefs.json 或全文缓存放入网站。未做第二步时，原站可以照常工作。正式部署暂未接入，重新打包需要重新生成外部索引。

网页按自然日期加载来源切片。HF 取 Daily 日期和列表位置，Radar 取 curated 的 added 日期并显示评分，同日按 ID 稳定排列，alphaXiv 取 UTC 观测日期与原始位置。相同论文多次出现时，范围内按来源保留最近日期的观测。热度和收录日含义不同，见论文信息页。切换到外部来源会解除隐式 L2 筛选，手动选择的层级仍保留。全部来源的近七天包含该时间段的外部发现和正式公告。来源原序仅对单一外部来源开放。

每篇用基础 ID 去重。已有论文通过 libraryDay 查询原索引，保留已读、收藏、L1 详情和 L2 报告。版本或摘要不一致的记录保留原版、提示待核对，不复用为新版简介。外部单独发现的论文没有 L1 分数。缺少元数据时跳过无标题的外部条目；没有简介时可查看原文摘要。外部摘要在搜索或展开时加载。

## 可选付费入口

必须先集成 PR #44 的正文过滤和 PR #43 的发现模块。明确指定少量基础 ID 才会请求模型，例如在上述第二条命令末尾添加 `--generate 2612.18207`。需要 DASHSCOPE_API_KEY。每轮至多 10 个未命中缓存的候选，每篇最多一次请求，不自动重试；这是手动试用保护，未接入生产费用账本。请串行执行并保留私有目录。缓存以 ID、版本、标题与摘要哈希、正文策略、模型配置和提示词绑定，记录实际正文摘要哈希和 usage。相同版本的 HTML 后续静默更正不会主动重新检查。进程在模型返回和保存之间中断仍可能重复收费。

沿用正式获取器的版本核验、访问策略及私有缓存。只用通过准入的 HTML 正文，排除参考文献列表和附录。超过 95,000 UTF-8 字节会明确跳过，不截断也不静默改用摘要。使用 qwen3.8-flash、关闭思考、输出上限 1024。单段速览沿用 V6.1 的讲述方式，不启动正式 L2、不评 R/T。数字和语义仍需抽查。

## 回归

`python -m unittest discover -s tests -v` 使用 Mock。可选的 `python tests/browser_external_snapshot.py /tmp` 仅针对本轮 004-A 固定回放和已有 MiroHand 稿件的本地站点，需 Chromium、Playwright。快照与私有缓存不提交。不要对实时榜单断言固定数量。
