# 外部正文速览和论文库预览

接续 [外部发现](paper-discovery.md)。以下预览命令与每日工作流相互独立。使用已有的 L2 Python 环境，在仓库根目录操作。

## 只读预览

```sh
python scripts/prepare_ohana.py /tmp/reader4
python -m paper_external --site /tmp/reader4 --state /tmp/ohana-discovery/discovery.json --private /tmp/ohana-private
python -m http.server 8654 --bind 127.0.0.1 --directory /tmp/reader4
```

使用全新的打包目录，避免残留旧切片。只在此目录写入外部索引，不要把 discovery.json、briefs.json 或全文缓存放入网站。未做第二步时，原站可以照常工作。只要存在 data/external/discovery.json，正式打包也会在验证历史报告后离线重建外部索引。预览不同快照应使用独立干净目录。

网页按自然日期加载来源切片。HF 取 Daily 日期和列表位置，Radar 取 curated 的 added 日期并显示评分，同日按 ID 稳定排列，alphaXiv 取 UTC 观测日期与原始位置。相同论文多次出现时，范围内按来源保留最近日期的观测。热度和收录日含义不同，见论文信息页。切换到外部来源会解除隐式 L2 筛选，手动选择的层级仍保留。全部来源的近七天包含该时间段的外部发现和正式公告。来源原序仅对单一外部来源开放。

每篇用基础 ID 去重。已有论文通过 libraryDay 查询原索引，保留已读、收藏、L1 详情和 L2 报告。版本或摘要不一致的记录保留原版、提示待核对，不复用为新版简介。外部单独发现的论文没有 L1 分数。缺少元数据时跳过无标题的外部条目；没有简介时可查看原文摘要。外部摘要在搜索或展开时加载。

## 可选付费入口

必须先集成 PR #44 的正文过滤和 PR #43 的发现模块。明确指定少量基础 ID 才会请求模型，例如在上述第二条命令末尾添加 `--generate 2612.18207`。需要 DASHSCOPE_API_KEY。每轮至多 10 个未命中缓存的候选，每篇最多一次请求，不自动重试；这是手动试用保护，未接入生产费用账本。请串行执行并保留私有目录。缓存以 ID、版本、标题与摘要哈希、正文策略、模型配置和提示词绑定，记录实际正文摘要哈希和 usage。相同版本的 HTML 后续静默更正不会主动重新检查。进程在模型返回和保存之间中断仍可能重复收费。

沿用正式获取器的版本核验、访问策略及私有缓存。只用通过准入的 HTML 正文，排除参考文献列表和附录。复用北京区 Flash 模型配置，对完整请求按 UTF-8 字节数加余量预检上下文，超限记录 context_limit，不截断也不改用摘要。使用 qwen3.8-flash、关闭思考、输出上限 1024。单段速览沿用 V6.1 的讲述方式，不启动正式 L2、不评 R/T。数字和语义仍需抽查。

## 回归

`python -m unittest discover -s tests -v` 使用 Mock。可选的 `python tests/browser_external_snapshot.py /tmp` 仅针对本轮 004-A 固定回放和已有 MiroHand 稿件的本地站点，需 Chromium、Playwright。快照与私有缓存不提交。不要对实时榜单断言固定数量。


## 每日自动更新

合并后默认关闭。启用需要 main 允许 Actions 写入数据、已有 PAPER_LIBRARY_ENABLED=true、Secrets DASHSCOPE_API_KEY 和 ALPHAXIV_API_KEY。设置仓库变量 OHANA_EXTERNAL=true 后，可以在 Ohana External Papers 手动执行首次初始化，此后每天 UTC 08:35（北京时间 16:35）运行。与日报和手动部署共用并发组，避免同时访问 arXiv 或写 main。关闭该变量停止新任务，历史外部数据仍参与网站打包。工作流没有飞书步骤。

HF 回查 3–7 日，Radar 读取最近 7 日 curated 新增，alphaXiv 只记当前实际取得的榜单。各来源不设名次过滤，沿用分页、API 范围及访问预算。未确认身份不猜测，未补齐元数据不付费。外部新增按 Ohana 首次外部发现 UTC 日期显示，可能包括库内首次被外部来源收录的论文。alphaXiv 默认显示最近一次有有效身份的观测，注意标注日期，不代表实时排名。选择历史日期或日期范围可查看期间匹配。已有 L2 首页不变。

data/external 下只提交公开来源元数据与观测 discovery.json、已通过检查的速览 briefs.json 和聚合计费用的逐篇 ledger.json。pilot.json 来自此前 MiroHand 和 Run 49734655560 的六篇速览；复用要求相同 ID、版本、Prompt、正文哈希及速览校验和。首次复用需要获取正文核对，后续直接按绑定复用。网站只导出阅读字段。不要将 Runner 临时目录、原始 HTML、解析稿、模型原始响应或认证信息提交到仓库。

按 UTC 日期计账。独立变量 OHANA_EXTERNAL_CNY 缺省 3 元，0 可只采集不生成。按估算输入与最大输出预留，收到 usage 后据此结算；无法核实用量时保留预留，不是账单硬上限。处理窗口约 120 分钟，单批最多 10 篇，无每日篇数配额，沿用全文单连接及至少 15 秒间隔。首次任务优先，旧失败按最早尝试日重试；同日不反复调用，提供商限制会停止补批。HTML 长期不可用、超出上下文或版本冲突可能一直待处理。每批写回 main，异常退出尽力保存最近本地状态。强制终止或 push 冲突可能丢失最后一批，不能保证恰好一次。检查 Actions 日志及 ledger 后再重试。

按需读取全文仅指基于已解析 HTML 正文生成速览。排除参考文献和附录依赖 DOM 标记及章节识别，正文引用编号保留；无标记的附录无法保证完全识别。没有新增 L1、L2、PDF 或其他模型调用链。
