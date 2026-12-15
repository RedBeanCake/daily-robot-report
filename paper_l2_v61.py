"""Six visible sections. Only schema paths and constraint names enter diagnostics."""

from copy import deepcopy
import json
from pathlib import Path
from paper_l2_editor import escape
from paper_l2_model_experiment import key as paper_key
from jsonschema import Draft202012Validator
from paper_l2_content import V3_SCHEMA, V3
from paper_l2_analysis import (
    unique_json_object,
    finite_float,
    reject_nonfinite,
    canonical_json,
    load_prompt,
)
from paper_l2_stage1 import check_request
from paper_signal_history import sha

VERSION = "ohana-v61"
KEYS = ("problem", "idea", "methods", "training", "results", "inspiration")
SCHEMA = deepcopy(V3_SCHEMA)
for key in ("task", "difference"):
    del SCHEMA["$defs"][key]
props = SCHEMA["properties"]
props["analysis"].update(
    required=list(KEYS),
    properties={
        k: dict(
            type="array",
            items={"$ref": "#/$defs/" + ("result" if k == "results" else "statement")},
            minItems=int(k in KEYS[:3]),
        )
        for k in KEYS
    },
)
props["limitations"] = dict(type="array", items={"$ref": "#/$defs/limitation"})
props["missing_information"]["properties"] = {
    k: {"$ref": "#/$defs/missing"} for k in (*KEYS[3:], "limitations")
}
VALIDATOR = Draft202012Validator(SCHEMA)
rubric = (
    load_prompt(V3)[0]
    .split("# 与 L1 共用的研究方向和评分依据")[1]
    .split("# 全文阅读报告")[0]
)
SYSTEM = (
    (Path(__file__).parent / "prompts/ohana-v61.md")
    .read_text(encoding="utf-8")
    .replace("{{L1_RUBRIC}}", rubric)
    .replace("{{SCHEMA}}", canonical_json(SCHEMA))
)


def inspect(answer, request):
    check_request(request)
    record = dict(
        paper=request.paper,
        prompt_version=VERSION,
        prompt_sha256=sha(SYSTEM.encode()),
        execution="received",
        content_status="unusable",
        diagnostics=[],
        references_valid=None,
    )
    repairs = record["repairs"] = []
    errors = record["diagnostics"]
    try:
        data = json.loads(
            answer,
            object_pairs_hook=unique_json_object,
            parse_constant=reject_nonfinite,
            parse_float=finite_float,
        )
        canonical_json(data).encode()
    except (ValueError, RecursionError, TypeError) as exc:
        errors.append(["root", type(exc).__name__])
        return record
    allowed = (
        set(props)
        | set(SCHEMA["$defs"])
        | set(KEYS)
        | {
            "text",
            "basis",
            "relevance",
            "inspiration",
            "score",
            "reason",
            "excluded",
            "uncertain",
            "exclusion",
            "uncertainty",
            "status",
        }
    )
    for err in VALIDATOR.iter_errors(data):
        path = ".".join(
            str(k) if type(k) == int or k in allowed else "?" for k in err.absolute_path
        )
        missing = (
            [k for k in err.validator_value if k not in err.instance]
            if err.validator == "required"
            else []
        )
        errors.append([path or "root", err.validator, missing])
    if errors:
        if (
            not isinstance(data, dict)
            or set(data) - set(props)
            or not isinstance(data.get("analysis"), dict)
        ):
            return record

        def valid(spec, value):
            return VALIDATOR.evolve(schema=spec).is_valid(value)

        kept = {}
        for k, spec in props.items():
            if k != "analysis" and k in data and valid(spec, data[k]):
                kept[k] = data[k]
        kept["analysis"] = {}
        for k, spec in props["analysis"]["properties"].items():
            rows = data["analysis"].get(k, [])
            if isinstance(rows, dict):
                rows = [rows]
            if isinstance(rows, list):
                kept["analysis"][k] = [v for v in rows if valid(spec["items"], v)]
        if not any(kept["analysis"].values()):
            return record
        data = kept
    a = data["analysis"]
    gaps = data.get("missing_information", {})
    for k in (*KEYS[3:], "limitations"):
        if k == "limitations" and data.get(k) and k in gaps:
            # A paper without a limitations chapter may still have supported limitations.
            del gaps[k]
            repairs.append("conflicting_limitations_gap")
        elif bool(a.get(k, data.get(k))) == bool(gaps.get(k)):
            errors.append([k, "missing_or_conflicting_status"])
    invalid = []

    def visit(x, path):
        if isinstance(x, list):
            for n, item in enumerate(x):
                visit(item, f"{path}.{n}")
        elif isinstance(x, dict):
            if set(x.get("block_ids", [])) - request.block_ids:
                invalid.append(path)
            for k, v in x.items():
                visit(v, path + "." + k)

    visit(data, "root")
    record["references_valid"] = not invalid
    for path in invalid:
        errors.append([path, "invalid_reference"])
    if invalid:
        for k, rows in [*a.items(), ("limitations", data.get("limitations", []))]:
            rows[:] = [x for x in rows if set(x["block_ids"]) <= request.block_ids]
        if any(path.startswith("root.reassessment.") for path in invalid):
            data.pop("reassessment", None)
    if any(a.get(k) for k in KEYS[:3]):
        data.update(paper=request.paper, schema_version=VERSION)
        record.update(
            response=data,
            content_status=(
                "partial" if errors else "repaired" if repairs else "complete"
            ),
            reassessment_valid="reassessment" in data,
        )
    return record


def rating(source):
    scores = source.get("reassessment")
    if scores:
        return dict(
            r=scores["relevance"]["score"],
            t=scores["inspiration"]["score"],
            excluded=scores["excluded"],
            uncertain=scores["uncertain"],
        )


def incomplete(source):
    return any(
        not source["analysis"].get(k)
        and source.get("missing_information", {}).get(k, {}).get("status")
        != "not_applicable"
        for k in KEYS
    )


def render(source, row):
    rt = rating(source)
    header = "**研究标签** " + " · ".join(map(escape, source.get("research_types", [])))
    if rt:
        header += f"  |  **R {rt['r']} / T {rt['t']}**"
    lines = [header]
    evidence = []

    def cite(label, entry):
        links = []
        for ref in entry["block_ids"]:
            anchor = row.get("anchors", {}).get(ref)
            links.append(
                f"[{ref}](https://arxiv.org/html/{paper_key(row)}#{anchor})"
                if anchor
                else ref
            )
        evidence.append("- " + label + " · " + " ".join(links))

    def fold(label, body):
        if body:
            lines.extend(
                [
                    "",
                    "<details>",
                    f"<summary>{label}</summary>",
                    "",
                    *body,
                    "",
                    "</details>",
                ]
            )

    for k, label in zip(
        KEYS,
        ["研究问题", "核心思路", "技术方法", "训练设置", "实验结果", "科研启发"],
        strict=True,
    ):
        lines.extend(["", "#### " + label, ""])
        entries = source["analysis"].get(k, [])
        if not entries:
            lines.append(
                escape(
                    source.get("missing_information", {})
                    .get(k, {})
                    .get("reason", "本次未获得可用内容")
                )
            )
        for i, x in enumerate(entries, 1):
            lines.extend([("- " if k == "results" else "") + escape(x["text"]), ""])
            cite(f"{label} {i}", x)
    fold(
        "摘要译文", [escape(source["abstract_zh"])] if source.get("abstract_zh") else []
    )
    limitations = []
    for i, x in enumerate(source.get("limitations", []), 1):
        limitations.append(
            ("- 作者说明 · " if x["basis"] == "author_claim" else "- 分析 · ")
            + escape(x["text"])
        )
        cite(f"研究局限 {i}", x)
    fold("研究局限", limitations)
    if rt:
        reasons = []
        for k, label in [
            ("relevance", "R"),
            ("inspiration", "T"),
            ("exclusion", "硬排除"),
            ("uncertainty", "不确定"),
        ]:
            x = source["reassessment"].get(k)
            if x:
                reasons.append(
                    "- " + label + " · " + escape(x.get("reason") or x.get("text"))
                )
                cite(label, x)
        fold("R/T 评分依据", reasons)
    fold("原文证据（编号仅供定位）", evidence)
    return "\n".join(lines)
