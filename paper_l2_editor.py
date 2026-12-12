"""Stage 2 only sees the indexed, already validated V3 analysis."""
from dataclasses import dataclass
import json
from pathlib import Path
import re

from paper_l2_analysis import canonical_json, reject_nonfinite, unique_json_object
from paper_l2_content import GROUPS, SECTIONS, gap_text, reading_report
from paper_l2_model_experiment import review_text

ROOT = Path(__file__).resolve().parent
VERSION = "paper-l2-editor-v1"
EXAMPLE = (ROOT / "docs/examples" / f"{VERSION}.json").read_text(encoding="utf8")
PROMPT = (ROOT / "prompts" / f"{VERSION}.md").read_text(encoding="utf8").replace("{{EXAMPLE}}", EXAMPLE)
NUMBER = re.compile(r"[-+−]?\d+(?:,\d{3})*(?:\.\d+)?%?")


def indexed(report):
    return {key: [value] if key == "core_idea" else value for key, value in report["analysis"].items()}


@dataclass(frozen=True)
class EditRequest:
    source: dict

    def messages(self):
        data = {key: [{k: v for k, v in entry.items() if k != "block_ids"} for entry in entries]
                for key, entries in indexed(self.source).items()}
        return [{"role": "system", "content": PROMPT},
                {"role": "user", "content": canonical_json({"analysis": data})}]


class InvalidEdit(ValueError):
    pass


def validate_edit(answer, source, checks):
    try:
        raw = json.loads(answer, object_pairs_hook=unique_json_object, parse_constant=reject_nonfinite)
    except (ValueError, RecursionError):
        raise InvalidEdit("invalid_json") from None
    if not isinstance(raw, dict) or set(raw) != set(SECTIONS):
        raise InvalidEdit("invalid_sections")
    edited = {}
    for key, originals in indexed(source).items():
        items = raw[key]
        if not isinstance(items, list) or bool(items) != bool(originals):
            raise InvalidEdit(f"{key}.coverage")
        edited[key] = []
        for item in items:
            if key == "results":
                refs = [item]
            else:
                if not isinstance(item, dict) or set(item) != {"text", "refs"}:
                    raise InvalidEdit(f"{key}.shape")
                refs = item["refs"]
            checks["links_checked"] += 1
            if (not isinstance(refs, list) or not refs
                    or any(type(i) is not int or not 1 <= i <= len(originals) for i in refs)
                    or len(set(refs)) != len(refs)):
                raise InvalidEdit(f"{key}.refs")
            entries = [originals[i - 1] for i in refs]
            ids = list(dict.fromkeys(b for e in entries for b in e["block_ids"]))
            if not ids:
                raise InvalidEdit(f"{key}.evidence")
            checks["valid_links"] += 1
            row = {"refs": refs, "block_ids": ids}
            if key == "results":
                if any(r["refs"] == refs for r in edited[key]):
                    raise InvalidEdit("results.duplicate")
                row["result"] = entries[0]
            else:
                text = item["text"]
                if not isinstance(text, str) or not text.strip():
                    raise InvalidEdit(f"{key}.text")
                if key == "task" and any(e.get("input") and e.get("output") for e in entries):
                    if "→" not in text or not all(part.strip() for part in text.split("→")):
                        raise InvalidEdit("task.input_output")
                facts = [{k: v for k, v in e.items() if k != "block_ids"} for e in entries]
                if set(NUMBER.findall(text)) - set(NUMBER.findall(canonical_json(facts))):
                    raise InvalidEdit(f"{key}.unsupported_number")
                if len({e.get("basis") for e in entries}) != 1:
                    raise InvalidEdit(f"{key}.mixed_basis")
                row.update(text=text, basis=entries[0].get("basis"))
            edited[key].append(row)
    return edited


def escape(value):
    return review_text(value, ())


def table_cells(result):
    def fields(*names):
        return " · ".join(str(result[k]) for k in names if result.get(k) is not None) or "—"
    return [fields("benchmark", "task", "condition"), fields("metric", "unit"),
            fields("method", "value") if result.get("value") is not None else result["text"],
            fields("baseline", "baseline_value")]


def render_edit(edited, source):
    lines, evidence, lengths = [], [], {}
    for title, group in GROUPS.items():
        lines.extend(["", f"#### {title}"])
        for key, label in group.items():
            lines.extend(["", f"**{label}**", ""])
            lengths[key] = 0
            if not edited[key]:
                gap = gap_text(source["missing_information"][key], str)
                lines.append(escape(gap))
                lengths[key] = len(gap)
            elif key == "results":
                lines.extend(["| 测试与条件 | 指标与单位 | 方法与结果 | 对照与结果 |", "|---|---|---|---|"])
            for n, item in enumerate(edited[key], 1):
                if key == "results":
                    cells = table_cells(item["result"])
                    lines.append("| " + " | ".join(map(escape, cells)) + " |")
                    lengths[key] += sum(map(len, cells))
                else:
                    prefix = {"analysis": "分析判断 · ", "author_claim": "作者说明 · "}.get(item["basis"], "")
                    lines.append("- " + prefix + escape(item["text"]))
                    lengths[key] += len(prefix + item["text"])
                refs = ", ".join(map(str, item["refs"]))
                evidence.append(f"- {label} {n} → Stage 1 {label} [{refs}] → " + ", ".join(item["block_ids"]))
    lines.extend(["", "<details>", "<summary>编辑条目与原文证据</summary>", "", *evidence, "", "</details>"])
    return lines, lengths


def comparison(rows):
    lines = ["# L2 科研编辑前后对照", "", "条目关联和 Block ID 存在性校验不代表语义正确。"]
    for row in rows:
        source = row["stage1"]
        paper_id = row["id"]
        lines.extend(["", f"## [{row['title']}](https://arxiv.org/abs/{paper_id})", ""])
        original = reading_report(source, escape)
        if row["edited"]:
            lines.extend([original[0], *render_edit(row["edited"], source)[0], "",
                          "<details>", "<summary>Stage 1 完整报告、译文、实验明细、评分与证据</summary>", "",
                          *original, "", "</details>"])
        else:
            lines.extend(["编辑未完成，以下为 Stage 1 原报告。", "", *original])
    return "\n".join(lines) + "\n"
