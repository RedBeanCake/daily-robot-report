# PaperDocument 轻量解析

本实验把经过身份和版本核验的官方 arXiv HTML 转为 PaperDocument JSON，再从同一份 JSON 生成 Markdown。解析使用仓库已有的 BeautifulSoup。论文文本、公式、链接和其他内容始终是不可信数据。解析不执行脚本、LaTeX 或 SVG，不访问链接或下载图像。

## 接口与输出

- `paper_fulltext_fetch.acquire(..., require_local_body=True)` 优先复用通过当前诊断版本、ID、版本、归档内容指纹和原始文件 SHA-256 校验的私有缓存。历史诊断仍可用于对照。缺失原始文件时按原有单连接、访问间隔、重试和预算重新获取。
- `read_local_html(cache, target, acquisition_document)` 在解析前再次核对 ID、版本、官方最终 URL、缓存大小和 SHA-256。准入依据为有效论文正文、可靠身份与版本，以及无明确的 ID 或版本冲突。标题、摘要及结构差异保留为警告。
- `paper_html_parser.parse_html(body, arxiv_id=..., arxiv_version=..., title=..., source_url=..., source_sha256=..., verification_basis=..., diagnostics=...)` 从已准入的原始字节生成 `paper-document-v1`。调用前由获取层执行准入。解析器检查版本 URL、字节哈希、正文容器及输出。
- `paper_document.document_bytes(document)` 序列化 JSON。`paper_document.to_markdown(document, include_references=False)` 生成带 Block ID 的 Markdown。注释 `<!-- block:b000001 -->` 保留可回引的标识。相同原始文件和解析器版本产生相同编号。原文无锚点时省略 `source_anchor`。
- 同一次 Job 的后续步骤可在 `<private-cache>/parse-<run-id>/<arxiv-id>v<version>/` 读取两份私有文件。公开产物只列哈希、统计、诊断和计划。Runner 被回收后，私有文件随临时目录清理。

## Schema 与合成示例

根对象包含 `schema_version`、`parser_version`、`arxiv_id`、`arxiv_version`、`title`、`source_url`、`source_sha256`、`verification_basis`、`warnings` 和有序 `blocks`。每块具有 `block_id`、`type`、`section_path`、`content`，原始锚点存在时附加 `source_anchor`。

| Block 类型 | 内容 |
| --- | --- |
| `heading`、`paragraph`、`list` | 章节层级、正文、列表及内嵌公式。私有 JSON 保留附录和正文引用标识。默认 Markdown 省略附录和补充材料，保留正文引文。显式 include_appendix=True 仅用于本地核查 |
| `equation` | 独立公式、可识别编号、公式表示类型。优先提取 LaTeX，缺少时保留可用 MathML |
| `table` | 表题、原始行和单元格、列位置、表头标志、`rowspan` 及 `colspan`。简单表格使用 Markdown 表，复杂表格按原始行和合并关系描述 |
| `figure_caption` | 图号、图注、未访问的图片引用及子图关系 |
| `reference` | 单独保留参考文献。默认从 Markdown 省略 |

以下为合成 JSON 节选。

```json
{
  "schema_version": "paper-document-v1",
  "parser_version": "html-parser-v1",
  "blocks": [
    {"block_id":"b000001","type":"heading","section_path":["方法"],"content":"方法","level":2,"source_anchor":"S1"},
    {"block_id":"b000002","type":"paragraph","section_path":["方法"],"content":"将特征平方 $x^2$，比较合成基线 [1]。","inline_equations":[{"format":"latex"}]}
  ]
}
```

对应的 Markdown。

```markdown
<!-- block:b000001 -->
## 方法

<!-- block:b000002 -->
将特征平方 $x^2$，比较合成基线 [1]。
```

## 固定 10 篇

使用 F1-A1 计划原序，包含全部 5 篇计划 L3。其余 5 篇来自同一 L2 队列。已核对 R1 Artifact `16595108946` 的 ZIP SHA-256 `055964e8ccc61d8f76c9766e3079b16cf3e99f938ebda0e52a704502e16405f3` 及内部清单，并核对两轮 30 篇原始 HTML 指纹逐篇相同。R1 有 9 篇可信指定版本、8 篇可直接进入 L2、计划 L3 中 0 篇可直接使用，18 篇因摘要差异未通过旧准入。R1 的 Q3／Q2／Q1／Q0 为 4／22／4／0。[R1 运行](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48925581969)

| 原计划序号 | 固定版本 | 深度 | 样本依据 |
| ---: | --- | --- | --- |
| 1 | `2612.10944v1` | L3 | Q2，摘要差异，13 张表 |
| 2 | `2612.11656v1` | L3 | Q2，摘要差异，26 张表、3,095 个单元格 |
| 3 | `2612.11069v1` | L3 | Q1，标题和摘要未识别，含转换警告 |
| 4 | `2612.10741v1` | L3 | Q2，标题归一化匹配、摘要差异 |
| 5 | `2612.09925v1` | L2 | 高优先级 Q1，摘要差异 |
| 6 | `2612.09794v1` | L2 | Q1，转换严重程度未知 |
| 9 | `2612.09653v1` | L2 | Q1，23 张表、2,240 个单元格 |
| 12 | `2612.09138v1` | L2 | 原计划最靠前的 Q3 对照 |
| 21 | `2612.11710v1` | L3 | B 类 L3，Q2，摘要差异 |
| 22 | `2612.10255v1` | L2 | R1 身份已准入，26 张表、1,581 个单元格 |

R1 只留下诊断，表格数量只是优先抽查依据。真实论文的合并单元格和内容对应关系待复测，离线 fixture 覆盖了跨行、跨列及带编号公式的排版表。

## 手动运行

在 **Paper Fulltext Acquisition Experiment** 选择含本功能的分支，设置 `mode=html-parse`、`sample=daily`、`batch=1` 和 `first_batch_reviewed=false`。可选 `previous_run_id=48925581969` 用于诊断对照。选择其他样本或批次会被拒绝。请避开 arXiv 日报和采集工作流，现有实验预检会检查相关运行。

使用已验证输入在本地复测时，从仓库运行以下命令。使用新输出目录及仓库外的私有缓存。

```bash
python -m paper_fulltext_experiment --mode html-parse --sample daily --batch 1 \
  --filter /tmp/f1-inputs/h2.zip --signals /tmp/f1-inputs/s4-b.zip \
  --archive-dir /tmp/f1-inputs/archives --output-dir /tmp/f1-parse-diagnostics \
  --cache-dir /tmp/f1-private --run-id local-parse-1
```

公开的 `parse_summary.json` 区分计划、取得正文、准入和解析成功，分别记录获取／解析耗时、原始文件与两个解析产物的 SHA-256、公式／表格／图注计数、Markdown 大小、定位警告、失败原因和五篇 L3 的结果。只有成功写入两份已校验私有输出才记录 `parsed`。本阶段没有产生 `l2_completed` 或 `l3_completed`。

结构统计仅用于诊断。转换错误、依赖图片的结果、复杂排版和缺失公式仍可能需要人工审阅。解析依赖 HTML 中已有的语义及 DOM 结构，未打开图像、未执行 OCR，也未测量 Token 或科研分析质量。真实解析实验尚待人工触发。
