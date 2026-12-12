"""Local Stage 2 recovery. Only trusted Stage 1 entries can supply evidence and results."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import json
import re
from unicodedata import normalize

from paper_l2_analysis import canonical_json, reject_nonfinite, unique_json_object
from paper_l2_content import GROUPS, RESULT_LABELS, SECTIONS, gap_text, reading_entry, reading_report
from paper_l2_editor import ROOT, InvalidEdit, escape, indexed

VERSION = "paper-l2-editor-v3"
EXAMPLE = (ROOT / "docs/examples" / f"{VERSION}.json").read_text(encoding="utf8")
PROMPT = (ROOT / "prompts" / f"{VERSION}.md").read_text(encoding="utf8").replace("{{EXAMPLE}}", EXAMPLE)


POLISH_VERSION = "paper-l2-editor-v4"
POLISH_EXAMPLE = (ROOT / "docs/examples" / f"{POLISH_VERSION}.json").read_text(encoding="utf8")
POLISH_PROMPT = (ROOT / "prompts" / f"{POLISH_VERSION}.md").read_text(encoding="utf8").replace("{{EXAMPLE}}", POLISH_EXAMPLE)
VISIBLE_RESULTS = 5


def source_id(section, index):
    return f"{section}:{index:02}"


@dataclass(frozen=True)
class ResilientRequest:
    source: dict
    polished: bool = False
    title: str = ""
    include_title: bool = False

    def messages(self):
        data = {}
        for section, entries in indexed(self.source).items():
            if self.polished and section == "limitations":
                continue
            data[section] = [{**{k: v for k, v in entry.items() if k != "block_ids"},
                              "source_id": source_id(section, i)} for i, entry in enumerate(entries, 1)]
        payload = {"analysis": data}
        if self.include_title:
            payload["title"] = self.title
        return [{"role": "system", "content": POLISH_PROMPT if self.polished else PROMPT},
                {"role": "user", "content": canonical_json(payload)}]


# Ignore identifiers such as Wan2.2-TI2V-5B. Preserve signs, percentages and scale.
MODEL = re.compile(r"[A-Za-z]+\d+(?:[.\-_/][A-Za-z0-9]+)*[A-Za-z]*|[A-Za-z]+-\d+[A-Za-z]+")
NUMBER = re.compile(r"[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:%|万|亿|[kKmMbB](?![A-Za-z])))?")
SCALE = {"k": 1000, "万": 10000, "m": 1000000, "亿": 100000000, "b": 1000000000}


def numbers(text):
    text = normalize("NFKC", text).replace("−", "-")
    for token in NUMBER.findall(MODEL.sub(" ", text)):
        suffix = token[-1].lower()
        value = token[:-1] if suffix in SCALE or suffix == "%" else token
        yield Decimal(value.replace(",", "")) * SCALE.get(suffix, 1), suffix == "%"


def risk(text, originals, checks):
    facts = canonical_json([{k: v for k, v in entry.items() if k != "block_ids"} for entry in originals])
    values = list(numbers(text))
    checks["numbers_checked"] += len(values)
    unsupported = set(values) - set(numbers(facts))
    if unsupported:
        checks["unsupported_numbers"] += len(unsupported)
        return "unconfirmed_number"
    for phrase in ("验证", "证明", "测试", "部署", "开源", "公开", "支持"):
        positive = "已(?:经)?" + phrase
        if (("未" + phrase in facts or "不" + phrase in facts)
                and re.search(positive, text) and not re.search(positive, facts)):
            return "polarity_conflict"
    return None


def as_list(value):
    return value if isinstance(value, list) else [value] if value is not None else []


def decode(answer, checks, polished):
    text = answer.strip().lstrip("\ufeff").strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.I | re.S)
    if fence:
        checks["format_repairs"].append("code_fence")
        text = fence[1]
    try:
        raw = json.loads(text, object_pairs_hook=unique_json_object, parse_constant=reject_nonfinite)
    except (ValueError, RecursionError):
        raise InvalidEdit("invalid_json") from None
    if not isinstance(raw, dict):
        raise InvalidEdit("unusable_output")
    if isinstance(raw.get("analysis"), dict) and not set(raw).intersection(SECTIONS):
        raw = raw["analysis"]
        checks["format_repairs"].append("analysis_wrapper")
    sections = {}
    for name, value in raw.items():
        key = re.sub(r"[\s_-]+", "_", name.strip().lower())
        if key in SECTIONS and not (polished and key == "limitations"):
            if key != name or not isinstance(value, list):
                checks["format_repairs"].append(key)
            sections.setdefault(key, []).extend(as_list(value))
    return sections


def inherited(key, i, entry, origin):
    row = {"refs": [i], "source_ids": [source_id(key, i)], "block_ids": entry["block_ids"], "origin": origin}
    if key == "results":
        row["result"] = entry
    else:
        row["text"] = reading_entry(key, entry, str, plain=True)
    return row


def original_items(source):
    return {key: [inherited(key, i, entry, "fallback") for i, entry in enumerate(entries, 1)]
            for key, entries in indexed(source).items() if key != "limitations"}


# Strip only isolated, explicitly named numeric settings, never arbitrary prose.
SETTING = re.compile(
    r"[,，]\s*(?:global batch size|batch size|peak learning rate|learning rate|training steps|"
    r"学习率|训练步数|分辨率|resolution)\s*[:：=为]?\s*"
    r"\d+(?:\.\d+)?(?:e[+-]?\d+|\s*[x×]\s*\d+)?(?=\s*(?:,(?!\d)|[，。；;]|$))", re.I)


def compact_result(result, title=""):
    """Never derive missing values from deltas or invent an experimental arm."""
    text = result["text"]
    scope = list(dict.fromkeys(result[k] for k in ("benchmark", "task") if result.get(k)))
    method = result.get("method")
    # Some Stage 1 records name the evaluated model only at the start of the conclusion.
    if not method and title:
        match = re.match(re.escape(title) + r"(?:-[a-zA-Z0-9]+)*(?=\s|[的在])", text)
        if match:
            method = match[0]
    if (scope and method and result.get("metric") and result.get("baseline") and result.get("unit")
            and result.get("condition")
            and all(type(result.get(k)) in (float, int) for k in ("value", "baseline_value"))):
        text = (f"{' / '.join(scope)}，{result['metric']}（{result['unit']}）"
                f"：{method} {result['value']} vs. {result['baseline']} {result['baseline_value']}")
    condition = result.get("condition")
    if condition and condition not in text:
        text += f"（{condition}）"
    return text


def recover(answer, source, checks, *, polished=False):
    checks.update(warnings=[], format_repairs=[], numbers_checked=0, unsupported_numbers=0, links_checked=0, valid_links=0)
    sections = decode(answer, checks, polished)
    edited = {}
    accepted = 0
    for key, originals in indexed(source).items():
        if polished and key == "limitations":
            continue
        items = edited[key] = []
        lookup = {source_id(key, i): i for i in range(1, len(originals) + 1)}
        restored = set()
        invalid_selections = []

        def warn(reason, action, position=None):
            checks["warnings"].append({"section": key, "item": position, "reason": reason, "action": action})

        def inherit(i, action):
            if i in restored:
                return
            restored.add(i)
            items.append(inherited(key, i, originals[i - 1], action))

        if not originals:
            continue
        for position, value in enumerate(sections.get(key, []), 1):
            obj = value if isinstance(value, dict) else {}
            selection = key in {"results", "base_model"}
            raw_refs = next((obj[k] for k in ("source_ids", "refs", "source_id", "id") if k in obj), None)
            if selection and isinstance(value, str):
                raw_refs = value
            ids = as_list(raw_refs)
            refs = list(dict.fromkeys(lookup[s.strip()] for s in ids if isinstance(s, str) and s.strip() in lookup))
            valid = bool(refs) and all(isinstance(s, str) and s.strip() in lookup for s in ids)
            checks["links_checked"] += 1
            checks["valid_links"] += int(valid)
            if selection:
                if key == "results" and any(k in obj for k in ("text", "value", "baseline_value", "unit", "condition")):
                    warn("generated_result_fields", "ignore_generated_fields", position)
                if not valid:
                    invalid_selections.append(position)
                for i in refs:
                    inherit(i, "selected")
                    accepted += 1
                continue
            text = value if isinstance(value, str) else obj.get("text")
            if not isinstance(text, str) or not text.strip() or re.search(r"[\ud800-\udfff]", text):
                warn("unusable_item", "restore_item" if refs else "skip", position)
                for i in refs:
                    inherit(i, "fallback")
                continue
            if not valid:
                refs = []
                warn("unconfirmed_reference", "omit_evidence", position)
            linked = [originals[i - 1] for i in refs]
            reason = risk(text, linked or originals, checks)
            if len({entry.get("basis") for entry in linked}) > 1:
                reason = "mixed_basis"
            if reason:
                warn(reason, "restore_item" if refs else "restore_section", position)
                for i in refs or lookup.values():
                    inherit(i, "fallback")
                continue
            items.append({"text": text.strip(), "refs": refs, "source_ids": [source_id(key, i) for i in refs],
                          "origin": "edited", "basis": linked[0].get("basis") if linked else None,
                          "block_ids": list(dict.fromkeys(b for entry in linked for b in entry["block_ids"]))})
            accepted += 1
        for position in invalid_selections:
            warn("invalid_selection", "retain_valid_selections" if items else "restore_section", position)
        if not items:
            if not invalid_selections:
                warn("missing_or_unusable", "restore_section")
            for i in lookup.values():
                inherit(i, "fallback")
        elif key == "task":
            covered = {i for item in items for i in item["refs"]}
            if len(items) < len(originals) or all(item["refs"] for item in items):
                for i in lookup.values():
                    if i not in covered:
                        warn("omitted_task", "restore_item", i)
                        inherit(i, "fallback")
    if not accepted:
        raise InvalidEdit("unusable_output")
    return edited


def render(edited, source, *, polished=False, title=""):
    overflow = []
    lines, evidence, details, lengths = [], [], [], {}
    for heading, group in GROUPS.items():
        lines.extend(["", f"#### {heading}"])
        for key, label in group.items():
            if polished and key == "limitations":
                continue
            lines.extend(["", f"**{label}**", ""])
            lengths[key] = 0
            if not edited[key]:
                text = gap_text(source["missing_information"][key], str)
                lines.append(escape(text))
                lengths[key] = len(text)
            for n, item in enumerate(edited[key], 1):
                if key == "results":
                    result = item["result"]
                    text = compact_result(result, title) if polished else result["text"]
                    condition = result.get("condition")
                    if not polished and condition and condition not in text:
                        text += f"（{condition}）"
                    fields = [f"**{name}** {escape(result[k])}" for k, name in RESULT_LABELS if result.get(k) is not None]
                    if fields:
                        details.append(f"- **Results {n}** " + " · ".join(fields))
                else:
                    prefix = {"analysis": "分析判断 · ", "author_claim": "作者说明 · "}.get(item.get("basis"), "")
                    text = prefix + item["text"]
                if polished and key == "training_set":
                    text = SETTING.sub("", text)
                text = " ".join(text.split())
                if polished and key == "results" and n > VISIBLE_RESULTS:
                    overflow.append("- " + escape(text))
                else:
                    lines.append("- " + escape(text))
                    lengths[key] += len(text)
                if item["block_ids"]:
                    evidence.append(f"- {label} {n} → " + ", ".join(item["source_ids"]) + " → " + ", ".join(item["block_ids"]))
            if key == "results" and overflow:
                lines.extend(["", "<details>", "<summary>其余结果</summary>", "", *overflow, "", "</details>"])
    for title, content in (("实验数值与比较条件", details), ("编辑条目与原文证据", evidence)):
        if content:
            lines.extend(["", "<details>", f"<summary>{title}</summary>", "", *content, "", "</details>"])
    return lines, lengths


def comparison(rows, *, polished=False):
    lines = ["# L2 科研编辑前后对照", "", "来源关联与数字检查仅提示风险，科研事实仍需核查。"]
    for row in rows:
        lines.extend(["", f"## [{row['title']}](https://arxiv.org/abs/{row['id']})", ""])
        source = row["stage1"]
        original = reading_report(source, escape)
        if polished or row["edited"]:
            items = row["edited"] or original_items(source)
            lines.extend([original[0], *render(items, source, polished=polished, title=row["title"])[0], "",
                          "<details>", "<summary>Stage 1 完整报告、译文、实验明细、评分与证据</summary>",
                          "", *original, "", "</details>"])
        else:
            lines.extend(original)
    return "\n".join(lines) + "\n"


def metrics(rows):
    counts = Counter(row["status"] for row in rows)
    warnings = [w for row in rows for w in row.get("validation", {}).get("warnings", [])]
    risks = [w for w in warnings if w["reason"] in {"invalid_selection", "generated_result_fields", "unconfirmed_number",
                                                   "mixed_basis", "polarity_conflict"}]
    return {"complete_edit_rate": counts["edited"] / len(rows),
            "partial_recovery_rate": counts["partial"] / len(rows),
            "full_fallback_rate": (counts["fallback"] + counts["not_executed"]) / len(rows),
            "usable_report_rate": sum(bool(r.get("after_characters")) for r in rows) / len(rows),
            "risk_warnings": dict(Counter(w["reason"] for w in risks)),
            "risk_actions": dict(Counter(w["action"] for w in risks))}
