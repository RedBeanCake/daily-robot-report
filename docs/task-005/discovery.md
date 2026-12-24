# 从未归类论文中寻找研究问题

截至主库 2026-12-23 公告日，公开阅读库有 2,404 篇论文。去掉已有路线的 108 篇，剩余 2,296 篇均有摘要。用这些论文的标题提出候选，再回到作者摘要核对，得到 6 组对读线索，共 18 篇不同论文。**这些线索还需要研究者判断。** 共同用词可能指问题、工具、比较对象或数据来源，不能据此认定方法相同、先后继承或最近升温。

## 从三个读法看证据强弱

- **人形机器人移动操作**　[HumanoidDojo](https://arxiv.org/abs/2612.11989v1) 用实际工作流设计基准，[EgoTrack](https://arxiv.org/abs/2612.25410v1) 用人类第一视角示范和少量遥操作，[Mimic-Free](https://arxiv.org/abs/2612.31359v1) 在多种任务上使用共享奖励。值得追问，基准能否分别测出走位失败、操作失败和两者衔接失败？三篇的证据角色不同，不能当成同榜成绩。
- **权重空间编程**　[Learn, Then Edit](https://arxiv.org/abs/2612.16706v1) 关心操作策略持续学习，[DriveSurgeon](https://arxiv.org/abs/2612.16385v1) 修补驾驶策略，[MSP](https://arxiv.org/abs/2612.20369v1) 将编辑对象扩展到架构。先问允许改动哪些部分，再找原任务能力保留测试。第三篇在扩展这一方法，不能由共同短语推断三者都只改权重。
- **动作捕捉数据集**　[RallyTT](https://arxiv.org/abs/2612.14158v1) 记录乒乓球运动，[MOTIF](https://arxiv.org/abs/2612.28923v1) 包含手指动作和语言标注，[PBM](https://arxiv.org/abs/2612.23233v1) 用舞者穿服装的动作探索机器人形态。这一组能引出采集方式与标注粒度的比较，作为同一控制任务的证据很弱。

以上是读过原句后的分析。页面自动生成的内容只包含标题短语、筛选数量、由原词触发的核查问题和三篇原句。

## 怎样产生和放弃候选

1. [发现模块](../../research_insights/discovery.py) 只处理主库与外部公开阅读库合并去重后、有摘要且 `routes` 为空的论文。标题中连续取 3 至 5 个英文词，连字符和空格视为等价，保留原拼写供展示。过滤纯泛词、介词边界等片段。26,131 种候选中，301 种出现在至少两篇标题里。
2. 用短语中最长的词建立倒排索引，再检查整个短语是否出现在同一句。句子须有结束标点、长度为 40 至 440 字符，并出现 we、our、presents 等作者陈述标志。跳过含否定、前人工作、基线等常见信号的句子。123 种短语至少找到一句。要求至少三篇摘要通过，其中至少两篇的标题也含该短语，剩下 15 种。
3. 优先选择研究场景较集中的候选，按命中论文中最常见场景所占比例、短语长度、标题与摘要同时命中数、摘要命中数依次降序排列。已有场景只影响排序。完全陌生的领域也能产生候选。名称来自标题，标识取规范化的短语，问题由例句中的原词选择预写模板。论文编号、热度和精读笔记不决定候选名称。
4. 每组先选标题与摘要同时命中的论文，再优先选有场景标记的论文，同级按编号排序。已展示过的论文不复用，组内舍弃重复原句。凑不齐三个例子或其中不足两篇有标题印证就跳过。跳过已选名称中的短片段，最多取六组，按摘要命中数展示。页上数量是通过筛选的论文数，可能大于例子数，也可能小于实际提到短语的篇数。

## 同一输入下的对照

基线取规范化后最常见的标题三词组，每篇至多计一次。同频按字典序，每组按编号取前三篇。两种方法各检查六组、十八个位置。

| 方法 | 前六组 | 例子中摘要含连续短语 | 不重复论文 |
|---|---|---:|---:|
| 标题词频 | vision language action、language action models、robot use agents、end to end、world action models、recursive self improvement | 11/18 | 16 |
| 标题与摘要核对 | Humanoid Loco-Manipulation、Whole-Body Motion、Real-to-Sim-to-Real、Agent-in-the-Loop、Weight-Space Programming、Motion-Capture Dataset | 18/18 | 18 |

基线前两组重复使用两篇论文，第四组把自动驾驶和低精度强化学习并列。新方法通过规则保证短语在摘要中可定位，**18/18 只验证出处，不能当作主题准确率**。中间版本以有场景标记的论文数优先，Multi-Agent Reinforcement Learning 把机器人导航、研究用训练系统和飞机避碰放进一组。改用同一场景占比后，该组退出前六。调参和核查使用同一截面，未做独立盲评。

三组恰有三篇命中。分别暂时移除 [GigaBrain-R0](https://arxiv.org/abs/2612.26856v1)、DriveSurgeon、PBM 后，Agent-in-the-Loop、Weight-Space Programming、Motion-Capture Dataset 各自消失。还原输入并倒序读取，六组顺序及原句均相同。固定单篇特征后重复运行五次，本机发现阶段中位 0.49 秒，范围 0.48 至 0.59 秒。每次重扫标题和摘要，不读全文，不调用外部模型。

**漏检案例**　四篇标题含 Visual-Inertial Odometry，但无一句过筛。[One-VIO](https://arxiv.org/abs/2612.12068v1) 和 [EgoFusion](https://arxiv.org/abs/2612.28282v1) 用 without 说明省去了标定信息或地图，整句被排除。[PokeVIO](https://arxiv.org/abs/2612.12970v1) 和 [PhysVIO](https://arxiv.org/abs/2612.20706v1) 在背景句使用全称。只用缩写、换同义词、仅有两篇或英文分句失败时也可能漏掉。旧场景参与排序会让陌生方向更难进入前六。

## 复现

在仓库根目录运行，`../ohana-site` 指向已准备好的公开站点。输出依赖语料和现有路线版本。

```bash
python3 -m unittest discover -s tests -p test_insight_discovery.py
python3 - <<'PY'
from collections import defaultdict
from pathlib import Path
from statistics import median
from time import perf_counter
from research_insights.memory import load
from research_insights.facets import features, normalize
from research_insights.discovery import discover

papers, _ = load(Path('../ohana-site').resolve(), Path.cwd())
facts = {k: features(p) for k, p in papers.items()}
pool = {k: papers[k] for k in sorted(papers) if papers[k].abstract and not facts[k]['routes']}
print(len(papers), len(pool))
titles = defaultdict(list)
for k, p in pool.items():
    words = normalize(p.title).split()
    for key in {' '.join(words[i:i+3]) for i in range(len(words)-2)}:
        titles[key].append(k)
base = sorted(titles.items(), key=lambda pair: (-len(pair[1]), pair[0]))[:6]
rows = [(name, k) for name, ids in base for k in ids[:3]]
print([name for name, _ in base], len({k for _, k in rows}),
      sum(f' {name} ' in f' {normalize(pool[k].abstract)} ' for name, k in rows))
result = discover(papers, facts)
seen = set()
for item in result:
    print(item['title'], item['support'])
    for example in item['examples']:
        k = example['id']
        assert k not in seen and example['quote'] in pool[k].abstract
        assert f" {normalize(item['title'])} " in f" {normalize(example['quote'])} "
        print(pool[k].key, example['quote'])
        seen.add(k)
    if item['support'] == 3:
        smaller = {i: p for i, p in papers.items() if i != item['examples'][-1]['id']}
        assert item['id'] not in {g['id'] for g in discover(smaller, facts)}
samples = []
for _ in range(5):
    start = perf_counter()
    assert result == discover(dict(reversed(papers.items())), facts)
    samples.append(perf_counter() - start)
print(len(seen), min(samples), median(samples), max(samples))
PY
```
