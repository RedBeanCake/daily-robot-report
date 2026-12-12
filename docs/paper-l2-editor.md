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
