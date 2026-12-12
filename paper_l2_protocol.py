"""The V2 model response and its projection into the L2 reading structure."""
from copy import deepcopy
import json
from pathlib import Path

from jsonschema import Draft202012Validator, validators

V2 = "paper-l2-analysis-v2"
NORMALIZED_V2 = "paper-l2-analysis-normalized-v2"
ADAPTER_VERSION = "paper-l2-v2-normalizer-v1"
ROOT = Path(__file__).resolve().parent
V2_SCHEMA = json.loads((ROOT / "schemas" / f"{V2}.json").read_bytes())
StrictIntegerValidator = validators.extend(Draft202012Validator, type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
    "integer", lambda _, instance: type(instance) is int))
V2_VALIDATOR = StrictIntegerValidator(V2_SCHEMA)

STATEMENT_KINDS = {
    "motivation": "Fact", "method": "Fact", "research_inspiration": "Recommendation",
    "evidence_and_limitations.author_claims": "Fact", "evidence_and_limitations.demonstrated": "Analysis",
    "evidence_and_limitations.unverified": "Analysis", "evidence_and_limitations.author_limitations": "Fact",
    "evidence_and_limitations.analysis_limitations": "Analysis",
}
OPTIONAL_METADATA = {
    "training": ("unit", "condition"), "experiments.protocols": ("benchmark", "dataset"),
    "experiments.key_results": ("benchmark", "dataset", "unit", "condition", "baseline"),
}
MISSING_SECTIONS = tuple(V2_SCHEMA["properties"]["missing_information"]["properties"])


def iter_evidence(parsed):
    pending = [((), parsed)]
    while pending:
        path, value = pending.pop()
        if path and path[-1] == "block_ids" and isinstance(value, list):
            for index, block_id in enumerate(value):
                yield (*path, index), block_id
        elif isinstance(value, dict):
            pending.extend(((*path, field), item) for field, item in reversed(value.items()))
        elif isinstance(value, list):
            pending.extend(((*path, index), value[index]) for index in range(len(value) - 1, -1, -1))


def safe_path(path, schema_fields):
    """Redact keys outside the schema vocabulary even in invalid nested objects."""
    return [part if type(part) is int or part in schema_fields else "<unknown>" for part in path]


def schema_fields(schema):
    if isinstance(schema, dict):
        yield from schema.get("properties", {})
        for child in schema.values():
            yield from schema_fields(child)
    elif isinstance(schema, list):
        for child in schema:
            yield from schema_fields(child)


def schema_diagnostics(errors, allowed):
    diagnostics = []
    for error in errors:
        if error.context:
            diagnostics.extend(schema_diagnostics(error.context, allowed))
            continue
        row = {"path": safe_path(error.absolute_path, allowed), "constraint": error.validator}
        if error.validator == "required":
            row["missing_fields"] = [name for name in error.validator_value if name not in error.instance]
        if row not in diagnostics:
            diagnostics.append(row)
    return diagnostics


def citation_diagnostics(parsed, block_ids, allowed):
    count = 0
    errors = []
    for path, block_id in iter_evidence(parsed):
        count += 1
        if not isinstance(block_id, str) or block_id not in block_ids:
            errors.append({"path": safe_path(path, allowed), "constraint": "block_id"})
    return {"citation_total": count, "citation_valid": count - len(errors)}, errors


def section(analysis, name):
    parent, dot, child = name.partition(".")
    return analysis[parent][child] if dot else analysis[parent]


def v2_issues(parsed, raw_errors):
    """Separate core coverage and contradictions from raw Schema compliance."""
    core_errors = [error for error in raw_errors if error["constraint"] != "additionalProperties"
                   and not any(field in error["path"] for field in ("block_ids", "unit", "condition", "baseline",
                                                                      "benchmark", "dataset"))]
    if not isinstance(parsed, dict):
        return False, []
    analysis = parsed.get("analysis")
    missing = parsed.get("missing_information", {})
    if not isinstance(analysis, dict) or not isinstance(missing, dict):
        return False, []
    contradictions, covered = [], True
    for name in MISSING_SECTIONS:
        try:
            items = section(analysis, name)
        except (KeyError, TypeError):
            items = None
        if isinstance(items, list) and items and name in missing:
            contradictions.append({"path": ["missing_information", name], "constraint": "conflicting_missing_information"})
        covered = covered and (bool(items) or name in missing)
    return covered and not core_errors and not contradictions, contradictions


def normalize_v2(raw, paper):
    """Project a validated response without filling in facts, citations, or values."""
    parsed = deepcopy(raw)
    analysis = parsed["analysis"]
    missing = parsed.get("missing_information", {})
    parsed["missing_information"] = {
        name: missing.get(name, {"status": "unknown"})
        for name in MISSING_SECTIONS if not section(analysis, name)
    }
    gaps = parsed["missing_information"]
    for name, kind in STATEMENT_KINDS.items():
        statements = [{**item, "kind": kind} for item in section(analysis, name)]
        wrapped = {"items": statements, **({"status": "reported"} if statements else gaps[name])}
        parent, dot, child = name.partition(".")
        if dot:
            analysis[parent][child] = wrapped
        else:
            analysis[parent] = wrapped
    for name, fields in OPTIONAL_METADATA.items():
        for item in section(analysis, name):
            for field in fields:
                item.setdefault(field, None)
    details = analysis["training"]
    analysis["training"] = {"details": details, **({"status": "reported"} if details else gaps["training"])}
    experiments = analysis["experiments"]
    if experiments["protocols"] or experiments["key_results"]:
        experiments["status"] = "reported"
    else:
        protocols, results = gaps["experiments.protocols"], gaps["experiments.key_results"]
        experiments.update(protocols if protocols == results else {"status": "unknown"})
    for field, kind in (("contribution", "Fact"), ("recommendation", "Recommendation")):
        parsed["overview"][field]["kind"] = kind
    for field in ("exclusion", "uncertainty"):
        statement = parsed["reassessment"].setdefault(field, None)
        if statement is not None:
            statement["kind"] = "Analysis"
    return {**parsed, "paper": dict(paper), "schema_version": NORMALIZED_V2}
