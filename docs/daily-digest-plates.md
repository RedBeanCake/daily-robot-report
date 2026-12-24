# 每日外部速读与全文图表

本次在独立分支上以 `main` 的 `f12ad28` 为起点。没有修改原始 L2 报告、历史账本、模型缓存、每日定时任务和金额上限。未调用付费模型，未发布网站。

## 为何昨天只显示了 38 篇双栏

日报取前一天的外部快照。12 月 23 日刊读取 12 月 22 日快照，将 HF 论文与首次发现的论文合并，再排除当日精选。12 月 23 日执行付费任务的成功记录是另一批数据。那天成功生成的 119 条都是新版双栏，但旧稿可以跨期出现，原有分栏补录只覆盖 12 月 22 日刊。

| 期次 | L2 | 新版双栏 | 旧稿整理 | 据摘要补写 | 总计 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 12 月 22 日 | 17 | 8 | 92 | 5 | 122 |
| 12 月 23 日 | 28 | 10 | 177 | 9 | 224 |
| 12 月 24 日预检 | 26 | 117 | 7 | 8 | 158 |

12 月 24 日的 7 篇旧稿由程序摘录，其余两期旧稿有当期编辑记录。预检时当日精选尚未入库，最终数目会随去重变化。12 月 23 日的 177 条核心思路均能在原速览中逐字定位。另 9 篇中 6 篇正文不可用，3 篇超出上下文限制，页面明确标注「仅据摘要」。没有逐篇重新精读原论文。

### 每次构建的检查

1. [打包程序](../scripts/prepare_ohana.py)先核对版本、报告内容摘要和可见段落。四个发布入口均启用 `--require-digest`。无法构造有效双栏或外部数据损坏时停止发布，保留上一版站点。单独调用 prepare 的旧接口仍支持只构建核心库。
2. [按期次汇总](../scripts/digest.py)按读者实际看到的论文去重，优先用同版 L2 及完整 `brief_sections`。旧版报告读 Task、Motivation、Core Idea，新版读研究问题、核心思路。核对两个非空且不同的字段。编辑补录须匹配期次、论文版本、来源类型和原文 SHA-256，经核对后只写入当期 `issue_brief`。
3. 没有编辑稿时，从旧 `brief` 或相同版本的作者摘要中提取问题和方法句，标明摘录来源。优先识别贡献转折，排除明显的结果句。缺乏分界时可能使用首句，直接从贡献开篇时会以标题标示研究主题。摘要可能是英文，分句和研究问题的语义仍可能有误。此检查保证两栏和来源可用，不能保证每句都是理想的中文概括。摘录不写回付费缓存。外部版本冲突时仅用本库实际展示版本的摘要，例如 SpatialRT 的 v2 和 v3。
4. [收费队列](../scripts/external_daily.py)先查两代缓存、同版本同摘要的编辑补录以及账本中生成、导入和未结清的预留。保留原有版本、标题、摘要、提示词和模型绑定。预留时即记录绑定。丢失已完成缓存或发生计费中断后需要先找回记录或核清账单。同版论文不会为了升级格式重新付费。新论文的正常任务仍受原日预算约束。

本地读真实数据模拟下一轮排队，186 篇补录中进入付费队列的数量为 0。再给调度器传入空缓存，保留真实账本，原有效缓存中的论文进入队列的数量仍为 0。未修改实际文件。

## 选图、裁切和回退

- [版面分析](../scripts/plate_layout.py)核验 PDF 身份、版本和报告文件名中的摘要，读取前 24 页的文字块。候选须有唯一编号。主图综合总览、架构、流程等图注、报告共用词及页序。技术方法图优先使用报告中的同版 arXiv HTML 锚点。实验表优先精确引用，再考虑基准名和结果词，降低超参数、训练数据和消融表的优先级。最多展示四项。共用词和位置只表示相关，不证明某个单元格支持该段全部结论。
- 在图注所在栏内，沿纵向检查空白、相邻段落、图题及页眉。表格向上和向下分别找细表线，避开照片形成的连续暗区。单栏只取对应栏，共用图注的多个子图整体保留。保留原图注、图例及表格内部的单位、分组和基线。表外脚注、无框表、扫描件、跨页和复杂图注仍可能识别失败。自动版不从像素重写数值。
- [生成程序](../scripts/plates.py)以 Poppler 在限制时间、内存及输出大小的子进程内栅格化。正文懒加载 144 dpi 图，点击后加载 288 dpi 图。手机可切换全图并横向查看。图像失败可打开同版 PDF 的目标页。没有足够定位证据时不插入。
- 公开图像要求明确版本、作者和允许复用的 XMP 许可。当前支持 CC BY 4.0、CC BY-SA 4.0、CC0 1.0。首屏有保留全部权利声明时也只链接。例如 WAMology 的元数据标为 BY-SA，首页另有保留全部权利声明。AMiND 只有 arXiv 分发许可。二者公开版均仅定位原页。[署名和许可](../library/plates/NOTICE.md)随公开裁图保留。第三方内容可能另有权利要求，发布前建议复核。
- [工作流](../.github/actions/plates/action.yml)在原流程结束后复用上次公开站点的图表，按报告文件名隔离版本，校验清单、图像哈希和尺寸。仓库内附本次 26 篇的公开清单与 12 张图表两种分辨率，约 5.4 MiB。只有论文库任务允许补充 PDF，优先近期高分论文，每轮最多尝试 8 篇，复用私有缓存和现有 robots、串行限速器。最多 12 个请求、160 MiB 总下载、40 MiB 单篇，下载时限 240 秒，不重试。其余构建只复用。图表步骤最多 8 分钟，失败可继续显示正文。全量覆盖取决于入库速度和许可。没有模型费用，仍有网络、运行时间和站点存储开销。

## 真实论文复核

26 篇均为已有报告对应版本，含双栏会议模板、单栏、全宽跨栏图、并排图、罗马数字及上下表题。共选出 24 张主图、2 张方法图、30 处实验对照。本地得到 29 张图和 23 张表，另 4 处因裁框不确定保留原页。公开构建仅包含 7 篇的 6 张图和 6 张表，另 42 处受许可限制、2 处因裁框不确定只显示原页。该组论文用于开发和人工看图，不能据此推断其他版式的成功率。

- AMiND 自动选图 2，跳过了图 1 的任务示例。第 9 页的图 3、4 分栏，避开上方的表 2。WAMology 选中图 1、图 6 和表 4，表 4 对应第三条真机实验。两篇既有手裁共 7 框，自动框与手裁框交并比为 0.970 至 0.984，仅用于回归。
- 初版把 DuplexWAM、Mira-Action 中紧跟表格的照片当作表线，还把 Res-JEPA 的两处面板标题当成页眉。复核后加入连续深色区域过滤和页眉居中条件。历史报告的折叠初稿不再参与可见段落计数。不同图表顺序不影响定位。
- 仍然回退的四处为 Touch in the Loop 表 2、BDM 表 3、4DTac 表 3 和 PipeKV 图 4。前两处未找到可靠的完整外边界，4DTac 的表题上下均有表格，PipeKV 的图与图注间距较大。另有两篇未选到高置信度总览图。保留链接比把下一张图或错误对照组拼进来更可靠。

下表的＊表示本地裁切也回退。点击图表列表可查公开清单。页码从 PDF 第一页起算。

| 版本 | 论文 | 自动定位 | 公开内嵌数 |
| --- | --- | --- | ---: |
| [2612.13532v1](https://arxiv.org/pdf/2612.13532v1) | Touch in the Loop | [图3 p.4、表2 p.8＊](../library/plates/2612.13532v1-f803204cc89620ba.md.json) | 0 |
| [2612.14078v1](https://arxiv.org/pdf/2612.14078v1) | GPS-VLA | [图1 p.1、表1 p.7](../library/plates/2612.14078v1-b566deb231f8ad90.md.json) | 2 |
| [2612.14495v1](https://arxiv.org/pdf/2612.14495v1) | Hybrid Episodic-Recurrent Memory-Augmented Vision-Language-Action Models for Long-Horizon Manipulation | [图1 p.3、表1 p.6](../library/plates/2612.14495v1-e4d9987cbf675076.md.json) | 2 |
| [2612.18383v1](https://arxiv.org/pdf/2612.18383v1) | Residual Velocity Steering | [图1 p.3、表I p.6](../library/plates/2612.18383v1-8730916a0308d46e.md.json) | 0 |
| [2612.20826v1](https://arxiv.org/pdf/2612.20826v1) | DuplexWAM | [图3 p.4、表5 p.8](../library/plates/2612.20826v1-d428af9fb2cdf022.md.json) | 0 |
| [2612.23894v1](https://arxiv.org/pdf/2612.23894v1) | SIFT-VLA | [图1 p.3、表I p.5](../library/plates/2612.23894v1-c58d74b4b457eeae.md.json) | 2 |
| [2612.24836v1](https://arxiv.org/pdf/2612.24836v1) | Mind the Cache | [图2 p.4、表1 p.8、图3 p.9、图4 p.9](../library/plates/2612.24836v1-b03efe238ba6e455.md.json) | 0 |
| [2612.27170v1](https://arxiv.org/pdf/2612.27170v1) | You Only Denoise Once | [图2 p.3、表2 p.6](../library/plates/2612.27170v1-e60decb27eb42cc6.md.json) | 0 |
| [2612.28519v1](https://arxiv.org/pdf/2612.28519v1) | CoWM | [图3 p.5、表2 p.7](../library/plates/2612.28519v1-a2e48a66fb84adf6.md.json) | 2 |
| [2612.29037v1](https://arxiv.org/pdf/2612.29037v1) | DirectAct | [图1 p.1、图2 p.3、表1 p.5](../library/plates/2612.29037v1-f4b80ae42afd30d2.md.json) | 0 |
| [2612.29333v1](https://arxiv.org/pdf/2612.29333v1) | WISP | [图1 p.1、表I p.5](../library/plates/2612.29333v1-4262ce1ababbf2fb.md.json) | 0 |
| [2612.29342v1](https://arxiv.org/pdf/2612.29342v1) | SwiftWAM | [图2 p.4、表1 p.8](../library/plates/2612.29342v1-ff00d8d132a8b02b.md.json) | 0 |
| [2612.29375v1](https://arxiv.org/pdf/2612.29375v1) | WAMology | [图1 p.1、图6 p.12、表4 p.21](../library/plates/2612.29375v1-510318d1e6799361.md.json) | 0 |
| [2612.30832v1](https://arxiv.org/pdf/2612.30832v1) | Res-JEPA | [图2 p.4、表1 p.6](../library/plates/2612.30832v1-6de3f4dc7ce8cb33.md.json) | 0 |
| [2612.30834v1](https://arxiv.org/pdf/2612.30834v1) | ManiCycle | [图1 p.1、表II p.5](../library/plates/2612.30834v1-bfdc3e9044418e51.md.json) | 0 |
| [2612.31136v1](https://arxiv.org/pdf/2612.31136v1) | Designing JEPAs for Control | [表3 p.13](../library/plates/2612.31136v1-1aebeb62e7f9d237.md.json) | 1 |
| [2612.31969v1](https://arxiv.org/pdf/2612.31969v1) | I Feel How You See | [图2 p.4、表3 p.8＊](../library/plates/2612.31969v1-65ce6ff85221e922.md.json) | 1 |
| [2612.35153v1](https://arxiv.org/pdf/2612.35153v1) | REARVIEW | [图2 p.4、表1 p.7](../library/plates/2612.35153v1-4f007ce533d4fff7.md.json) | 0 |
| [2612.35193v1](https://arxiv.org/pdf/2612.35193v1) | DR-JEPA | [图2 p.2、表1 p.8](../library/plates/2612.35193v1-3315b0384782fc90.md.json) | 0 |
| [2612.35259v1](https://arxiv.org/pdf/2612.35259v1) | RoboNemesis | [图2 p.2、表I p.4、图3 p.4](../library/plates/2612.35259v1-04e9016f76343c60.md.json) | 0 |
| [2612.36281v1](https://arxiv.org/pdf/2612.36281v1) | 4DTac | [图2 p.4、表3 p.7＊](../library/plates/2612.36281v1-49e44c0d03753872.md.json) | 0 |
| [2612.36753v1](https://arxiv.org/pdf/2612.36753v1) | HA-WAM | [图2 p.5、表1 p.8](../library/plates/2612.36753v1-dc94089fe16da554.md.json) | 0 |
| [2612.36781v1](https://arxiv.org/pdf/2612.36781v1) | Mira-Action | [图2 p.4、表1 p.6](../library/plates/2612.36781v1-06c5e228da4fc0be.md.json) | 0 |
| [2612.37516v1](https://arxiv.org/pdf/2612.37516v1) | RUA-Arena | [图1 p.1、表2 p.6](../library/plates/2612.37516v1-757fdf8bcd9992e3.md.json) | 0 |
| [2612.37544v1](https://arxiv.org/pdf/2612.37544v1) | Decouple to Plan, Recouple to Control | [表1 p.7](../library/plates/2612.37544v1-86585b3e2c8e9ff1.md.json) | 0 |
| [2612.37657v1](https://arxiv.org/pdf/2612.37657v1) | PipeKV | [图2 p.4、表2 p.6、图4 p.6＊](../library/plates/2612.37657v1-679bf1e1a69bba88.md.json) | 2 |

## 复现和验收

使用 Python 3.12、仓库现有依赖、Linux prlimit 和 Poppler。公开站点构建、单元测试、浏览器检查以及本地 PDF 复核都不需要模型密钥。下面的目录名应是新的。浏览器检查需另装 Playwright 和 Chromium。

```bash
python -m unittest discover -s tests
node --check library.js
node tests/test_digest_order.js
python scripts/prepare_ohana.py /tmp/ohana-public --require-digest
python -m http.server 9321 --bind 127.0.0.1 --directory /tmp/ohana-public
# 在另一终端执行
python tests/browser_daily_evidence.py /tmp/ohana-public http://127.0.0.1:9321/
```

本地审阅时将表中同版 PDF 保存为 `2612.24836v1.pdf` 等文件，放在仓库和站点之外，使用单独目录。下面不发网络请求。不要将私有预览目录作为发布源。

```bash
PYTHONPATH=. python tests/replay_report_plates.py /tmp/ohana-pdfs
python scripts/prepare_ohana.py /tmp/ohana-local --require-digest
python -m scripts.plates /tmp/ohana-local --pdf-dir /tmp/ohana-pdfs --private-preview
```

单元测试 459 项通过。Chromium 在 1440 和 390 像素各检查了当前可选期次的 1500 个外部条目，双栏均可读。另有下一期预检 158 个条目，各期之间不去重。两种构建在这两个宽度均核对了 56 处定位和原文页码，公开版 12 张、本地版 52 张均能加载、放大、切换并关闭。另在 320 像素抽查 AMiND、WAMology 和 GPS-VLA 的 9 处定位。测试基于本地打包结果。真实 GitHub Actions 的定时任务、账单和线上发布未运行。
