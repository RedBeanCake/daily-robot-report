# 周报与专题判断如何回放

[返回研究洞察](README.md) · [构建与验证](validation.md) · [存档工具](../../research_insights/history.py) · [测试](../../tests/test_insight_history.py)

**看近期进展用滚动七天，追踪同一期周报用 UTC 自然周。** 两者都按主库公告日筛选初版。自然周用周一的日期标识，周日为上限，进行中的一周只计算到主库最后一个公告日。索引最多展示最近四个自然周。周界固定后，同一周的候选和解释仍可能变化，所以另外提供本地版本记录。

## 两种变化的实测

本次使用 `f12ad28` 的公开论文数据。下列对照在临时副本运行，保留了当前报告、外部发现和当下的筛选规则。实验回答的是固定其他条件、改变一个输入后重建的结果。没有把今天的重算当成当时读者收到的周报。

**主库多一个公告日。** 在读者索引中先去掉 12 月 23 日，再恢复这一天。统计去重且符合周报时间条件的论文，早期论文可以作为对照，不计入本期新增。

| 口径 | 截至 12 月 22 日 | 截至 12 月 23 日 | 同一批论文去了哪里 |
| --- | --- | --- | --- |
| 最近七天 | 16–22 日，596 篇 | 17–23 日，610 篇 | 23 日进入 118 篇，16 日移出 104 篇，净增 14 篇 |
| 本自然周 | 21–22 日，296 篇 | 21–23 日，414 篇 | 23 日进入 118 篇，此前两天的论文仍在本期 |
| 上个自然周 | 14–20 日，562 篇 | 14–20 日，562 篇 | 16 日的 104 篇两次都属于这期 |

按两端论文 ID 核对每期展示的组合。滚动窗口原有 10 组，保留 6 组，新增 8 组。本自然周原有 7 组，保留 5 组，新增 8 组。即使原论文都还在候选池里，展示名额和同一篇不重复推荐的规则也会让部分配对退出。上个自然周的 6 组全部保留。

**同一篇论文换版。** 把 [WorldMemory v1](https://arxiv.org/abs/2612.18403v1) 的 12 月 14 日原始公告和摘要放回同日读者记录，去掉仅绑定 v2 的报告，再切回 [v2](https://arxiv.org/abs/2612.18403v2) 和 12 月 15 日的替换记录。这个实验没有恢复历史初筛标志。按当前可验证的输入，旧版符合初版条件，14–20 日有 563 篇。恢复 v2 后这一周回到 562 篇，替换版本没有在 15 日再算一次新增。已有论文的更新可以改变已结束周的覆盖数。数字只反映这套筛选规则和材料覆盖，无法用于推断研究热度。

- 14–20 日的自然周保留了原有 6 组对读。10–16 日的滚动周覆盖从 472 变为 471 篇，重新选择后 6 组中有 2 组变了。例如「视频与动作联合生成」中，2612.20880 的对照由 2612.11841 换成了 2612.13532。一次版本替换也可能改变其他论文的自动配对。
- 「具身记忆」中这篇论文的来源从作者摘要变为 L2 部分报告，新增了实验与局限段落。支持归入「操作中的状态保持」的摘要原句没有改变。因有报告的论文在路线内排得更靠前，它从第 18 位移至第 12 位。这个顺序变化不表示方法效果提高。

## 保存、阅读和比较

在仓库根目录执行。以下目录都在仓库之外。已用本版代码准备读者站点时可跳过首行。构建命令要求新的输出目录。

```bash
python scripts/prepare_ohana.py ../ohana-site --require-insights
python -m research_insights.history --archive ../ohana-history capture ../ohana-site
python -m research_insights.history --archive ../ohana-history list
python -m research_insights.history --archive ../ohana-history show first --week 2026-12-21
python -m research_insights.history --archive ../ohana-history show first --rolling 2026-12-16
python -m research_insights.history --archive ../ohana-history show latest --topic memory
python -m research_insights.history --archive ../ohana-history show first --topic memory --json
```

下次更新后，从新站点再存一次，沿用原存档目录。

```bash
python scripts/prepare_ohana.py ../ohana-next --require-insights
python -m research_insights.history --archive ../ohana-history capture ../ohana-next
python -m research_insights.history --archive ../ohana-history diff first latest --week 2026-12-21
python -m research_insights.history --archive ../ohana-history diff first latest --topic memory --json
```

- `capture` 只读取已构建的公开研究索引、内容校验过的分片，以及用于核验论文版本与内容哈希的公开 Markdown 报告。相邻两次内容一致时返回同一版本。没有定时任务、模型调用或默认写入。先前没有存过的原始判断无法补录。
- `show` 可用从 1 开始的编号，也可用 `first`、`latest` 选择含该周或专题的最早、最近一份记录。只读存档即可回放。`--week` 以自然周周一为键，`--rolling` 以滚动七天的截止日为键。每份报告保留当时的比较、限制、追问和双侧证据。专题保留阅读顺序、建议理由、路线归属及相关对读。候选专题单列。加 `--json` 可导出完整字段。
- `diff` 的 `first` 起点按所选周或专题查找，`latest` 终点取整个存档最新一版。即使某周退出展示，也会对照原引用在新索引中的版本、报告、日期、来源及可用段落。退出窗口的自然周和滚动周分别列在 `absentWeeks`、`absentRolling`，不会解释为撤回。专题中移出一篇同样不能说明旧判断已被反驳。实际比对值见 `changes` 中的 `path`、`before` 和 `after`。
- `recordedAt` 是本机真正保存判断的 UTC 时间，`asOf` 是主库的公告截止日，周报另有本期 `start` 与 `end`。报告和精读的生成时间可能未知。两次存档之间首次出现的证据，只能说明本地何时观察到，无法证明作者何时得到该结果。

## 复现实验

```bash
python -m unittest tests.test_insight_history -v
```

若要在上述数据截面重做两项实测，先构建 `../ohana-site`，然后在仓库根目录执行。每项对照使用独立的临时存档。执行完毕会清理实验副本。

```bash
python - <<'PY'
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from research_insights.build import publish
from research_insights.history import capture, difference
from research_insights.memory import encoded, read

base = Path('../ohana-site').resolve()
with TemporaryDirectory() as folder:
    work = Path(folder)
    for case in ('day22', 'v1', 'day23'):
        site = work / case
        copytree(base / 'library', site / 'library')
        if case == 'day22':
            index = read(site, 'library/index.json')
            index['days'] = [x for x in index['days'] if x['date'] <= '2026-12-22']
            (site / 'library/index.json').write_bytes(encoded(index))
        if case == 'v1':
            path = 'library/days/2026-12-14.json'
            rows = read(site, path)
            paper = next(p for p in rows if p['id'] == '2612.18403')
            paper.update(version=1, archive=paper['date'], report='', protocol='', title_zh='')
            (site / path).write_bytes(encoded(rows))
        publish(site, Path.cwd(), work / 'cache.sqlite')
        result = read(site, 'insights/index.json')
        for kind in ('weeks', 'calendar'):
            for week in result[kind]:
                print(case, kind, week['start'], week['end'], week['coverage'], len(week['items']))
    for case in ('day22', 'v1'):
        archive = work / (case + '-history')
        first = capture(work / case, archive)
        last = capture(work / 'day23', archive)
        assert last == capture(work / 'day23', archive)
        for key in ('calendar', 'rolling'):
            a, b = (row['snapshot'][key] for row in (first, last))
            for x, y in zip(sorted(a, reverse=True), sorted(b, reverse=True)):
                old = {(p['a'], p['b']) for p in a[x]['items']}
                new = {(p['a'], p['b']) for p in b[y]['items']}
                print(case, key, x, y, '保留', len(old & new), '换出', old - new, '换入', new - old)
        for scope in [('topics', 'memory'), ('calendar', '2026-12-14')]:
            for edit in difference(first, last, scope)['changes']:
                if edit['path'][-1] in ('version', 'source', 'coverage', 'ids'):
                    print(case, edit['path'], edit['before'], '→', edit['after'])
PY
```

## 保管边界

每版是独立只读 JSON，包含前一版的 SHA-256 和本版校验值。工具以硬链接发布完整文件，遇到同号写入会失败，不替换旧版。读写时校验顺序及内容。应选支持硬链接的本地文件系统，用独立目录并另做备份。文件所有者仍可删除末尾版本或重写整条记录。校验链无法证明发布人身份，也无法恢复丢失的文件。

每次保存完整投影中的相关判断、证据和曾引用论文的后续可见材料，未复制整篇报告或原文 PDF。上述两组实验每版约 1.1–1.3 MB。空间开销随版本数和跟踪论文数增长。存档不由公开网站加载，发布流程也不会自动保留或备份它。
