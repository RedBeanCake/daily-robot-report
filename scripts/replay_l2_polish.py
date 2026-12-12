"""Offline display comparison for the fixed T3-C11 run. No model or network access."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from paper_l2_content import GROUPS
from paper_l2_resilient import comparison, render
from scripts.fulltext_experiment_inputs import verify_file

TECHNICAL = "240978af74096b8969920a8dbc9048d6cd95181de8f16c2bd27e3fe9536efa50"
REVIEW = "e1ae7ec99176f1d54eaf2d30472690f27e464f2134b8836605b0a0a2378b6988"


def replay(technical, review, output):
    verify_file(technical, TECHNICAL)
    verify_file(review, REVIEW)
    with ZipFile(technical) as archive:
        rows = json.loads(archive.read("editor_results.json"))
    with ZipFile(review) as archive:
        if comparison(rows).encode() != archive.read("review.md"):
            raise ValueError("Historical review does not match the original renderer")
    output.mkdir(parents=True, exist_ok=False)
    for row in rows:
        title = row["title"]
        before = row["after"]
        _, after = render(row["edited"], row["stage1"], polished=True, title=title)
        lines = [f"# {title} 阅读报告对照", "",
                 "[Run 48998294115](https://github.com/RedBeanCake/daily-robot-report/actions/runs/48998294115)"
                 " 的同一份历史编辑结果。仅回放展示，未重新生成 Difference、筛选结果或改写训练数据。",
                 "按原顺序展示前五项结果，其余折叠。仅隐藏可明确识别的训练参数。字符数不含标题及折叠内容。",
                 "", "| 栏目 | 调整前 | 离线调整后 |", "|---|---:|---:|"]
        for group in GROUPS.values():
            for key, label in group.items():
                lines.append(f"| {label} | {before[key]} | {after.get(key, '仅展开')} |")
        lines.append(f"| 正文合计 | {sum(before.values())} | {sum(after.values())} |")
        for polished, heading in [(True, "调整后 · 离线展示"), (False, "调整前 · 原实验")]:
            body = comparison([row], polished=polished).split("\n## ", 1)[1]
            lines.extend(["", f"## {heading}", "", "### " + body])
        (output / f"{title}.md").write_text("\n".join(lines), encoding="utf8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("technical", "review", "output"):
        cli.add_argument(name, type=Path)
    replay(**vars(cli.parse_args()))
