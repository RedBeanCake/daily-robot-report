"""Wire protocol and reading reports for the isolated L2 content experiment."""
from copy import deepcopy
import json
from pathlib import Path

from paper_l2_protocol import StrictIntegerValidator

V3 = "paper-l2-analysis-v3"
NORMALIZED_V3 = "paper-l2-analysis-normalized-v3"
V3_ADAPTER = "paper-l2-v3-normalizer-v1"
V3_SCHEMA = json.loads((Path(__file__).resolve().parent / "schemas" / f"{V3}.json").read_bytes())
V3_VALIDATOR = StrictIntegerValidator(V3_SCHEMA)

GROUPS = {
    "整体逻辑": {"task": "Task", "motivation": "Motivation", "challenge": "Challenge", "core_idea": "Core Idea",
                 "difference": "Difference"},
    "技术方法": {"methods": "Methods", "base_model": "Base Model", "training_set": "Training Set"},
    "实验验证": {"benchmark": "Benchmark", "baselines": "Baselines", "results": "Results"},
    "科研判断": {"limitations": "Limitations", "inspiration": "Inspiration"},
}
SECTIONS = tuple(key for group in GROUPS.values() for key in group)
OPTIONAL_SECTIONS = tuple(V3_SCHEMA["properties"]["missing_information"]["properties"])
RESULT_METADATA = tuple(name for name in V3_SCHEMA["$defs"]["result"]["properties"] if name not in {"text", "block_ids"})
GAP_LABELS = {"not_reported": "原文未报告", "insufficient_parse": "解析信息不足", "not_applicable": "不适用",
              "insufficient_evidence": "原文证据不足", "unknown": "未知"}


def v3_issues(parsed, raw_errors):
    if not isinstance(parsed, dict):
        return False, []
    analysis, missing = parsed.get("analysis"), parsed.get("missing_information", {})
    if not isinstance(analysis, dict) or not isinstance(missing, dict):
        return False, []
    contradictions = [{"path": ["missing_information", key], "constraint": "conflicting_missing_information"}
                      for key in OPTIONAL_SECTIONS if analysis.get(key) and key in missing]
    if raw_errors or contradictions:
        return False, contradictions
    core_addressed = all(analysis.get(key) or key in missing for key in ("motivation", "challenge", "difference"))
    research_addressed = all(analysis.get(key) or missing.get(key, {}).get("status") == "not_applicable"
                             for key in ("training_set", "benchmark", "results"))
    comparisons_addressed = all((item.get("prior_approach") and item.get("closest_methods")) or item.get("evidence_gap")
                                for item in analysis.get("difference", ()))
    return core_addressed and research_addressed and comparisons_addressed, contradictions


def normalize_v3(raw, paper):
    parsed = deepcopy(raw)
    analysis = parsed["analysis"]
    missing = parsed.get("missing_information", {})
    for key in OPTIONAL_SECTIONS:
        analysis.setdefault(key, [])
    parsed["missing_information"] = {key: missing.get(key, {"status": "unknown"})
                                     for key in OPTIONAL_SECTIONS if not analysis[key]}
    label_entries(analysis, parsed["reassessment"])
    return {**parsed, "paper": dict(paper), "schema_version": NORMALIZED_V3}


def label_entries(analysis, scores):
    for key in SECTIONS:
        if not analysis[key]:
            continue
        entries = [analysis[key]] if key == "core_idea" else analysis[key]
        for entry in entries:
            if key == "inspiration":
                entry["kind"] = "Recommendation"
            elif key == "challenge" or entry.get("basis") == "analysis":
                entry["kind"] = "Analysis"
            else:
                entry["kind"] = "Fact"
    if scores is not None:
        for key in ("exclusion", "uncertainty"):
            if (statement := scores.setdefault(key, None)) is not None:
                statement["kind"] = "Analysis"


def content_characters(value):
    if isinstance(value, dict):
        return sum(content_characters(item) for key, item in value.items() if key not in {"kind", "basis", "block_ids"})
    if isinstance(value, list):
        return sum(map(content_characters, value))
    return len(str(value)) if type(value) in (str, int, float) else 0


def report_lengths(report):
    sections = {key: content_characters(report["analysis"][key])
                + len(report["missing_information"].get(key, {}).get("reason", "")) for key in SECTIONS}
    body = sum(sections.values())
    visible = {}
    for key in SECTIONS:
        entries = report["analysis"][key]
        if entries:
            visible[key] = sum(len(reading_entry(key, item, str, plain=True))
                               for item in ([entries] if key == "core_idea" else entries))
        else:
            visible[key] = len(gap_text(report["missing_information"][key], str))
    visible_body = sum(visible.values())
    abstract = len(report.get("abstract_zh", ""))
    total = body + abstract + content_characters(report.get("research_types")) + content_characters(report["reassessment"])
    return {"visible_section_characters": visible, "visible_body_characters": visible_body,
            "other_sections_characters": visible_body - visible["methods"],
            "methods_share_of_visible_body": visible["methods"] / visible_body,
            "section_characters": sections, "reading_body_characters": body, "report_characters": total,
            "abstract_characters": abstract, "methods_characters": sections["methods"],
            "methods_share_of_report": sections["methods"] / total, "methods_share_of_reading_body": sections["methods"] / body}


def task_io_counts(tasks):
    return {"task_entries": len(tasks), "with_input": sum(bool(task.get("input")) for task in tasks),
            "with_output": sum(bool(task.get("output")) for task in tasks),
            "with_both": sum(bool(task.get("input") and task.get("output")) for task in tasks)}


def reading_report(report, escape):
    """Render the V3 report with reading and scoring citations in folded areas."""
    reassessment, analysis = report["reassessment"], report["analysis"]
    relevance, inspiration = (reassessment[key]["score"] if reassessment else "未知"
                              for key in ("relevance", "inspiration"))
    tags = " · ".join(map(escape, report.get("research_types", []))) or "未知"
    lines = [f"**研究标签** {tags}  |  **R {relevance} / T {inspiration}**", "",
             "<details>", "<summary>中文摘要翻译</summary>", "", f"- {escape(report.get('abstract_zh', '未知'))}", "", "</details>"]
    evidence, result_details = [], []
    for title, fields in GROUPS.items():
        lines.extend(["", f"#### {title}"])
        for key, label in fields.items():
            lines.extend(["", f"**{label}**"])
            entries = [analysis[key]] if key == "core_idea" and analysis[key] else analysis[key] or []
            if not entries:
                lines.append("- " + gap_text(report["missing_information"][key], escape))
            for index, item in enumerate(entries, 1):
                lines.append("- " + reading_entry(key, item, escape))
                evidence.append(f"- **{label} {index}**{citations(item)}")
                if key == "results":
                    details = [f"**{name}** {escape(item[field])}" for field, name in RESULT_LABELS
                               if item.get(field) is not None]
                    if details:
                        result_details.append(f"- **Results {index}** " + " · ".join(details))
    if result_details:
        lines.extend(["", "<details>", "<summary>实验数值与比较条件</summary>", "", *result_details, "", "</details>"])
    lines.extend(["", "<details>", "<summary>正文证据引用（按栏目与条目顺序）</summary>", "", *evidence, "", "</details>"])
    lines.extend(["", "<details>", "<summary>R/T 评分依据与证据</summary>", ""])
    if reassessment is None:
        return [*lines, "复评信息不完整，未采用评分和排除判断。", "", "</details>", ""]
    for key, label in (("relevance", "R"), ("inspiration", "T")):
        item = reassessment[key]
        lines.append(f"- **{label} {item['score']}** {escape(item['reason'])}{citations(item)}")
    for flag, key, label in (("excluded", "exclusion", "硬排除"), ("uncertain", "uncertainty", "不确定")):
        item = reassessment[key]
        detail = f" · {escape(item['text'])}{citations(item)}" if item is not None else ""
        lines.append(f"- **{label}** {'是' if reassessment[flag] else '否'}{detail}")
    return [*lines, "", "</details>", ""]


RESULT_LABELS = (
    ("benchmark", "基准"), ("task", "任务"), ("metric", "指标"), ("method", "方法"),
    ("value", "数值"), ("unit", "单位"), ("baseline", "基线"), ("baseline_value", "基线数值"),
    ("condition", "比较条件"),
)


def gap_text(gap, escape):
    reason = f" · {escape(gap['reason'])}" if "reason" in gap else ""
    return GAP_LABELS[gap["status"]] + reason


def citations(item):
    return f" 〔{', '.join(item['block_ids'])}〕"


def reading_entry(section, item, escape, *, plain=False):
    """Share the visible prose between Markdown rendering and character counts."""
    if section == "task":
        text = escape(item["task"])
        if item.get("scenario"):
            text = f"在{escape(item['scenario'])}中，{text}"
        io = []
        if item.get("input"):
            io.append("输入为" + escape(item["input"]))
        if item.get("output"):
            io.append("输出为" + escape(item["output"]))
        if io:
            text += ("" if text.endswith(("。", "！", "？")) else "。") + "，".join(io)
        return text if text.endswith(("。", "！", "？")) else text + "。"
    if section == "difference":
        parts = []
        if item.get("prior_approach"):
            parts.append(escape(item["prior_approach"]))
        if item.get("closest_methods"):
            parts.append("最接近的工作是" + "、".join(map(escape, item["closest_methods"])))
        parts.append(escape(item["technical_change"]))
        if item.get("evidence_gap"):
            parts.append(escape(item["evidence_gap"]))
        text = "".join(part if part.endswith(("。", "！", "？")) else part + "。" for part in parts)
    else:
        text = escape(item["text"])
    if "basis" in item:
        label = "基于证据的分析" if item["basis"] == "analysis" else "作者说明" if section == "limitations" else "作者主张"
        text = f"{label} {text}" if plain else f"**{label}** {text}"
    return text
