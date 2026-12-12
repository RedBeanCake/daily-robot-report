"""Opt-in Stage 1 recovery. Returned raw responses are private, never public artifacts."""
from dataclasses import replace
from decimal import Decimal
import json
import re

from paper_l2_analysis import ModelCallError, canonical_json, inspect_response
from paper_l2_content import V3, V3_SCHEMA, V3_VALIDATOR, label_entries, normalize_v3
from paper_l2_dashscope import DashScopeL2Backend
from paper_l2_resilient import POLISH_VERSION, ResilientRequest
from paper_signal_history import sha

VERSION = "paper-l2-stage1-resilience-v1"
PARTIAL = "paper-l2-partial-v3-v1"
MODEL = "qwen3.8-flash"
DEFS = V3_SCHEMA["$defs"]


def check_request(request):
    """Recheck the trusted prepare_l2 binding before dispatch and recovery."""
    data = json.loads(request.user_message)
    source = data["source"]
    if (request.protocol != V3 or data["paper"] != request.paper or type(request.version) is not int
            or type(data["paper"]["version"]) is not int or canonical_json(data) != request.user_message
            or frozenset(data["block_ids"]) != request.block_ids
            or sha(data["paper_markdown"].encode()) != request.markdown_sha256
            or sha(data["archive_abstract"].encode()) != request.target_abstract_sha256
            or sha(source["title"].encode()) != request.target_title_sha256
            or source["paper_document_sha256"] != request.paper_document_sha256
            or source["markdown_sha256"] != request.markdown_sha256
            or source["source_sha256"] != request.source_sha256
            or source["parser_version"] != request.parser_version):
        raise ValueError("Stage 1 input binding mismatch")
    del data["paper"]["input_sha256"]
    if sha(canonical_json(data).encode()) != request.input_sha256:
        raise ValueError("Stage 1 input hash mismatch")


def spelling(key):
    return re.sub(r"[ _-]", "", key).lower()


def check_identity(raw, paper):
    # Extra identity declarations are never allowed to override the bound context.
    expected = {"id": paper["id"], "paperid": paper["id"], "arxivid": paper["id"], "version": paper["version"],
                "arxivversion": paper["version"], "inputsha256": paper["input_sha256"]}
    for name, value in raw.items():
        key = spelling(name)
        if key == "paper":
            if not isinstance(value, dict):
                raise ValueError("Ambiguous paper identity")
            check_identity(value, paper)
        elif key in expected and (type(value) is not type(expected[key]) or value != expected[key]):
            raise ValueError("Conflicting Stage 1 identity")


def valid(schema, value):
    return V3_VALIDATOR.evolve(schema=schema).is_valid(value)


class Recovery:
    def __init__(self, block_ids):
        self.ids = block_ids
        self.repairs = []
        self.losses = []
        self.unverified = []
        self.bad_refs = []
        self.positions = {}

    def clean(self, value, schema, path):
        """Follow only declared V3 fields. Never merge colliding aliases."""
        if "$ref" in schema:
            schema = DEFS[schema["$ref"].split("/")[-1]]
        if schema.get("type") == "array":
            if not isinstance(value, list):
                self.repairs.append([path, "wrap"])
                value = [value]
            items = [self.clean(v, schema["items"], f"{path}.{i}") for i, v in enumerate(value)]
            if schema.get("uniqueItems"):
                if path.endswith(".block_ids"):
                    kept = [v for v in items if isinstance(v, str) and v in self.ids]
                    if len(kept) != len(items):
                        self.bad_refs.append(path)
                        self.losses.append([path, "invalid_reference"])
                    items = kept
                if all(isinstance(v, str) for v in items):
                    unique = list(dict.fromkeys(items))
                    if unique != items:
                        self.repairs.append([path, "deduplicate"])
                    return unique
            return items
        if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict) and schema.get("properties"):
            self.repairs.append([path, "unwrap"])
            value = value[0]
        if not isinstance(value, dict) or not schema.get("properties"):
            return value
        fields = schema["properties"]
        names = {spelling(k): k for k in fields}
        output, seen = {}, set()
        for name, item in value.items():
            key = names.get(spelling(name))
            if key is None:
                self.repairs.append([path, "ignore_extra"])
                continue
            location = f"{path}.{key}"
            if key in seen:
                output.pop(key, None)
                self.losses.append([location, "ambiguous_alias"])
                continue
            seen.add(key)
            if name != key:
                self.repairs.append([location, "field_spelling"])
            child = DEFS["statement"] if key in ("exclusion", "uncertainty") and item is not None else fields[key]
            item = self.clean(item, child, location)
            if key in ("value", "baseline_value") and isinstance(item, str):
                # Accept only a standalone decimal with a lossless JSON round trip.
                token = item.strip()
                if re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", token) and len(token) <= 64:
                    number = json.loads(token)
                    if Decimal(str(number)) == Decimal(token):
                        item = number
                        self.repairs.append([location, "decimal_string"])
            if key == "closest_methods" and not valid(child, item):
                self.repairs.append([location, "omit_invalid_optional"])
                continue
            if (key not in schema.get("required", ()) and not child.get("items")
                    and key not in ("exclusion", "uncertainty") and not valid(child, item)):
                if key in ("value", "baseline_value", "condition", "unit", "method", "baseline", "benchmark"):
                    self.losses.append([location, "invalid_metadata"])
                else:
                    self.repairs.append([location, "omit_invalid_optional"])
                continue
            output[key] = item
        return output

    def sections(self, data):
        analysis = data.get("analysis")
        analysis = analysis if isinstance(analysis, dict) else {}
        missing = data.get("missing_information", {})
        gaps, kept = {}, {}
        for key, field in V3_SCHEMA["properties"]["analysis"]["properties"].items():
            entries = analysis.get(key, [])
            if key == "core_idea":
                entries = [entries] if key in analysis else []
            accepted = []
            self.positions[key] = []
            for i, item in enumerate(entries):
                if valid(field.get("items", field), item):
                    self.positions[key].append(i)
                    accepted.append(item)
                    continue
                path = f"analysis.{key}.{i}"
                self.losses.append([path, "unusable_item"])
                if not isinstance(item, dict) or not item.get("block_ids"):
                    self.bad_refs.append(path)
                if isinstance(item, dict):
                    self.unverified.append({"path": path, "status": "unverified",
                                            "basis": item.get("basis") if item.get("basis") in ("author_claim", "analysis")
                                            else "unknown", "item": item})
            kept[key] = (accepted[0] if accepted else None) if key == "core_idea" else accepted
            gap = missing.get(key) if isinstance(missing, dict) else None
            if not accepted:
                gaps[key] = gap if not entries and gap else {"status": "unknown"}
            elif gap:
                self.losses.append([key, "conflicting_gap"])
        return kept, gaps


def recover_v3(content, paper, block_ids):
    """Internal wire adapter. Paper and the complete evidence allowlist come from a trusted request."""
    state = Recovery(block_ids)
    result = {"adapter_version": VERSION, "paper": dict(paper), "content_status": "unusable",
              "response": None, "repairs": state.repairs, "losses": state.losses,
              "source_indices": state.positions, "unverified": state.unverified,
              "references_valid": None, "facts_verified": None}
    raw, _, first = inspect_response(content, block_ids, V3)
    first["full_validation_passed"] = bool(first["json_valid"] and not first["errors"])
    result["first_output"] = first
    if not isinstance(content, str):
        return result
    fence = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", content, re.I | re.S)
    if fence:
        state.repairs.append(["root", "code_fence"])
        raw, _, _ = inspect_response(fence[1], block_ids, V3)
    if isinstance(raw, list) and len(raw) == 1:
        raw = raw[0]
        state.repairs.append(["root", "unwrap"])
    if not isinstance(raw, dict):
        return result
    check_identity(raw, paper)
    data = state.clean(raw, V3_SCHEMA, "root")
    analysis, gaps = state.sections(data)
    _, _, diagnostics = inspect_response(canonical_json(data), block_ids, V3)
    diagnostics["full_validation_passed"] = False
    result["normalized_validation"] = diagnostics
    scores = data.get("reassessment")
    scoring_ok = (valid(DEFS["reassessment"], scores)
                  and not any(path.startswith("root.reassessment.") for path, _ in state.losses))
    if not scoring_ok:
        state.losses.append(["reassessment", "incomplete_or_conflicting"])
    if isinstance(scores, dict):
        for key in ("relevance", "inspiration", "exclusion", "uncertainty"):
            item = scores.get(key)
            if item is not None and (not isinstance(item, dict) or not item.get("block_ids")):
                state.bad_refs.append("reassessment." + key)
    result["references_valid"] = not state.bad_refs if diagnostics["citation_total"] or state.bad_refs else None
    result["invalid_reference_paths"] = state.bad_refs
    result["reassessment_valid"] = scoring_ok
    result["unknown_sections"] = [k for k, gap in gaps.items() if gap["status"] == "unknown"]
    if not any(analysis.values()):
        return result
    if (not diagnostics["errors"] and diagnostics["core_content_complete"]
            and not state.losses and not result["unknown_sections"]):
        diagnostics["full_validation_passed"] = True
        response = normalize_v3(data, paper)
        status = "repaired" if state.repairs else "complete"
    else:
        # Separate type prevents a partial record from masquerading as a strict completion.
        status = "partial"
        response = {"paper": dict(paper), "schema_version": PARTIAL, "analysis": analysis,
                    "missing_information": gaps, "reassessment": scores if scoring_ok else None}
        for key in ("research_types", "abstract_zh"):
            if valid(V3_SCHEMA["properties"][key], data.get(key)):
                response[key] = data[key]
        label_entries(analysis, response["reassessment"])
    result.update(content_status=status, response=response)
    return result


def parse_stage1(request, content):
    check_request(request)
    record = recover_v3(content, request.paper, request.block_ids)
    record.update(parse_hashes=request.parse_hashes, parser_version=request.parser_version,
                  prompt_version=request.prompt_version or V3, prompt_sha256=sha(request.messages()[0]["content"].encode()),
                  response_sha256=sha(content.encode()) if isinstance(content, str) else None)
    return record


def analyze(request, first):
    profile = first.profile
    check_request(request)
    if profile.requested != MODEL or profile.thinking != "default":
        raise ValueError("Expected default-thinking qwen3.8-flash")
    output = {"stage1_attempts": first.attempts, "model": MODEL, "editor_version": POLISH_VERSION,
              "stage1_thinking": "default", "stage2_thinking": "off", "adapter_version": VERSION,
              "stage2": None, "paper": request.paper}
    try:
        reply = first.generate(request.messages())
    except ModelCallError:
        return dict(output, execution="failed", content_status="unusable", error=first.failure)
    output.update(execution="received", actual_model=reply.model, private_raw_response=reply.content)
    try:
        record = parse_stage1(request, reply.content)
    except ValueError:
        return dict(output, content_status="unusable", error="identity_conflict")
    output.update(record)
    return output


def editor_request(source, title):
    if source and any(v for k, v in source["analysis"].items() if k != "limitations"):
        return ResilientRequest(source, polished=True, title=title, include_title=True)


def run_candidate(request, client, profile, budget, secret):
    """Private one-paper experiment, with the caller's existing DashScope ledger."""
    from scripts.l2_editor_experiment import edit

    output = analyze(request, DashScopeL2Backend(client, profile, budget, 32768))
    title = json.loads(request.user_message)["source"]["title"]
    if candidate := editor_request(output.get("response"), title):
        second = DashScopeL2Backend(client, replace(profile, thinking="off"), budget, 8192)
        output["stage2"] = edit(candidate, second, secret)
    return output
