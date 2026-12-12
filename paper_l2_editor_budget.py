"""Observational metrics for editorial structure. No length-based rejection."""
from collections import Counter
import re

# Inclusive bounds for whole sections. Task count comes from the pinned source.
BUDGETS = {
    "task": (50, 100, None, None),
    "motivation": (30, 50, 1, 1),
    "challenge": (30, 50, 1, 1),
    "core_idea": (30, 60, 1, 1),
    "difference": (50, 100, 1, 2),
    "methods": (300, 500, 2, 5),
    "base_model": (20, 50, 1, 1),
    "training_set": (40, 80, 1, 2),
    "benchmark": (40, 80, 1, 2),
    "baselines": (20, 60, 1, 1),
    "results": (100, 200, 3, 5),
    "limitations": (40, 80, 1, 2),
    "inspiration": (40, 80, 1, 2),
}


def task_coverage(items, originals):
    """Report source coverage and textual cues separately from semantic accuracy."""
    counts = Counter(i for item in items for i in item["refs"])
    omitted = [i for i in range(1, len(originals) + 1) if not counts[i]]
    formats = Counter()
    inputs, outputs = set(), set()
    for item in items:
        text = item["text"]
        parts = re.split(r"→|->|⇒|=>|⟶|➜", text, maxsplit=1)
        arrow = len(parts) == 2 and all(part.strip() for part in parts)
        formats["arrow" if arrow else "prose_or_other"] += 1
        for i in item["refs"]:
            original = originals[i - 1]
            if arrow or "输入" in text or (original.get("input") and original["input"] in text):
                inputs.add(i)
            if arrow or "输出" in text or (original.get("output") and original["output"] in text):
                outputs.add(i)
    return {"source_tasks": len(originals), "covered": len(counts), "omitted_refs": omitted,
            "one_per_task": not omitted and len(items) == len(originals) == sum(counts.values()),
            "source_with_input": sum(bool(t.get("input")) for t in originals),
            "source_with_output": sum(bool(t.get("output")) for t in originals),
            "formats": dict(formats), "input_cues": len(inputs), "output_cues": len(outputs),
            "both_cues": len(inputs & outputs)}


def status(value, low, high):
    return "below" if value < low else "above" if value > high else "within"


def measure(edited, source, lengths):
    tasks = task_coverage(edited["task"], source["analysis"]["task"])
    sections = {}
    for name, (low, high, minimum, maximum) in BUDGETS.items():
        if name not in lengths:
            continue
        n = len(edited[name])
        if name == "task":
            minimum = maximum = tasks["source_tasks"]
        reasons = []
        if lengths[name] > high and n:
            if n > maximum:
                reasons.append("excess_items")
            if name == "task" and tasks["source_tasks"] > 1:
                reasons.append("multiple_tasks")
            if name == "results":
                reasons.append("source_table_and_qualifiers")
            if not reasons:
                reasons.append("long_items")
        sections[name] = {
            "items": n, "characters": lengths[name],
            "length_status": status(lengths[name], low, high) if n else "unavailable",
            "count_status": status(n, minimum, maximum) if n else "unavailable",
            "overrun_factors": reasons,
        }
    total = sum(lengths.values())
    return {"sections": sections, "tasks": tasks, "body_status": status(total, 800, 1300),
            "methods_share": lengths["methods"] / total}


def summarize(rows, sections=BUDGETS):
    measured = [row["budget_metrics"] for row in rows if "budget_metrics" in row]
    tasks = [m["tasks"] for m in measured]
    checks = [row["validation"] for row in rows if "validation" in row]
    return {"tasks": {key: sum(t[key] for t in tasks) for key in
                      ("source_tasks", "covered", "input_cues", "output_cues", "both_cues")},
            "validation_totals": {key: sum(check.get(key, 0) for check in checks) for key in
                                  ("numbers_checked", "unsupported_numbers", "links_checked", "valid_links")},
            "measured": len(measured), "body_status": dict(Counter(m["body_status"] for m in measured)),
            "overrun_factors": dict(Counter(reason for m in measured for section in m["sections"].values()
                                             for reason in section["overrun_factors"])),
            "sections": {name: {field: dict(Counter(m["sections"][name][field] for m in measured))
                                for field in ("length_status", "count_status")} for name in sections}}
