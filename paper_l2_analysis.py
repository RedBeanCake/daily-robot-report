"""Prepare and validate one full-paper L2 analysis without a configured model service."""
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
import json
import math
from pathlib import Path

from jsonschema import Draft202012Validator

from arxiv_collector import normalize_id
from paper_analysis_scheduler import analysis_key, hashes_valid, validate_analysis_state
from paper_document import PDF_PARSER_VERSION, back_matter, body_ids, document_bytes, to_markdown
from paper_filter_v3 import PROMPT_PATH as L1_PROMPT_PATH, PROMPT_VERSION as L1_PROMPT_VERSION, classify
from paper_fulltext_structure import official_html_identity
from paper_l2_content import NORMALIZED_V3, V3, V3_ADAPTER, V3_SCHEMA, V3_VALIDATOR, normalize_v3, v3_issues
from paper_l2_protocol import (ADAPTER_VERSION, NORMALIZED_V2, V2, V2_SCHEMA, V2_VALIDATOR, citation_diagnostics,
                               normalize_v2, schema_diagnostics, schema_fields, v2_issues)
from paper_priority import screening_status
from paper_signal_history import sha

VERSION = "paper-l2-analysis-v1"
ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "schemas" / f"{VERSION}.json").read_bytes())
VALIDATOR = Draft202012Validator(SCHEMA)
PROTOCOLS = {VERSION: (SCHEMA, VALIDATOR), V2: (V2_SCHEMA, V2_VALIDATOR), V3: (V3_SCHEMA, V3_VALIDATOR)}
NORMALIZERS = {V2: normalize_v2, V3: normalize_v3}
NORMALIZED_PROTOCOLS = {V2: (NORMALIZED_V2, ADAPTER_VERSION), V3: (NORMALIZED_V3, V3_ADAPTER)}
CONTENT_CHECKS = {V2: v2_issues, V3: v3_issues}
SCHEMA_FIELDS = {name: frozenset(schema_fields(schema)) for name, (schema, _) in PROTOCOLS.items()}
RUBRIC_HEADINGS = ("# 1. Research Interests", "# 2. Hard Exclusion Rules", "# 3. Conditional Research Areas",
                   "# 4. Research Relevance", "# 5. Technical Inspiration", "# 6. Contribution Extraction")


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


CONCISE_PROMPT = "paper-l2-analysis-v3-concise-1"


def load_prompt(protocol=VERSION, prompt_version=None):
    """Reuse the active L1 rubric, changing only references to its abstract-only input."""
    prompt_version = prompt_version or protocol
    template = (ROOT / "prompts" / f"{prompt_version}.md").read_text(encoding="utf-8")
    source = L1_PROMPT_PATH.read_text(encoding="utf-8")
    rubric_positions = [source.index("\n" + heading + "\n") for heading in RUBRIC_HEADINGS]
    if rubric_positions != sorted(rubric_positions):
        raise ValueError("Unexpected L1 rubric structure")
    rubric = source[rubric_positions[0]:rubric_positions[-1]].strip()
    rubric = rubric.replace("如果摘要不足以确定", "如果全文证据不足以确定").replace("必须以摘要中的实际内容", "必须以全文中的实际内容")
    system = template.replace("{{L1_RUBRIC}}", rubric).replace("{{RESPONSE_SCHEMA}}", canonical_json(PROTOCOLS[protocol][0]))
    if protocol in NORMALIZERS:
        example = json.loads((ROOT / "docs" / "examples" / f"{prompt_version}.json").read_bytes())
        system = system.replace("{{RESPONSE_EXAMPLE}}", canonical_json(example))
    return system, sha(source.encode())


SYSTEM_PROMPT, L1_RUBRIC_SHA256 = load_prompt()
SYSTEM_PROMPT_SHA256 = sha(SYSTEM_PROMPT.encode())
PROMPTS = {VERSION: SYSTEM_PROMPT, **{name: load_prompt(name)[0] for name in NORMALIZERS}}
PROMPTS[CONCISE_PROMPT] = load_prompt(V3, CONCISE_PROMPT)[0]


def protocol_metadata(protocol, prompt_version=None):
    prompt_version = prompt_version or protocol
    if prompt_version != protocol and (protocol, prompt_version) != (V3, CONCISE_PROMPT):
        raise ValueError("Incompatible L2 prompt and protocol")
    schema, adapter = NORMALIZED_PROTOCOLS.get(protocol, (VERSION, None))
    return {"prompt_version": prompt_version, "prompt_sha256": sha(PROMPTS[prompt_version].encode()),
            "model_output_schema_version": protocol,
            "schema_version": schema, "adapter_version": adapter}


@dataclass(frozen=True)
class L2Request:
    paper_id: str
    version: int
    input_sha256: str
    source_sha256: str
    paper_document_sha256: str
    markdown_sha256: str
    parser_version: str
    block_ids: frozenset
    target_title_sha256: str
    target_abstract_sha256: str
    user_message: str
    protocol: str = VERSION
    prompt_version: str | None = None

    @property
    def paper(self):
        return {"id": self.paper_id, "version": self.version, "input_sha256": self.input_sha256}

    @property
    def content_hashes(self):
        return {"title_sha256": self.target_title_sha256, "abstract_sha256": self.target_abstract_sha256}

    @property
    def parse_hashes(self):
        return {"body_sha256": self.source_sha256, "paper_document_sha256": self.paper_document_sha256,
                "markdown_sha256": self.markdown_sha256}

    def messages(self):
        return [{"role": "system", "content": PROMPTS[self.prompt_version or self.protocol]},
                {"role": "user", "content": self.user_message}]


def prepare_l2(document, target, *, markdown=None, protocol=VERSION, archive_abstract=None, prompt_version=None):
    """Bind a verified PaperDocument to the planned ID, version and archive title."""
    if protocol not in PROTOCOLS:
        raise ValueError("Unsupported L2 model output protocol")
    protocol_metadata(protocol, prompt_version)
    archived = document_bytes(document)
    paper_id, version = target["id"], target["version"]
    hashes = target.get("content_hashes")
    url = document["source_url"]
    if document["parser_version"] == PDF_PARSER_VERSION:
        pinned = f"https://arxiv.org/pdf/{paper_id}v{version}"
        valid_url = (url in (pinned, pinned + ".pdf")
                     and document["verification_basis"] == "explicit_version_declaration")
    else:
        valid_url = official_html_identity(url) == (paper_id, version)
    if (not hashes_valid(hashes) or type(version) is not int
            or (document["arxiv_id"], document["arxiv_version"]) != (paper_id, version)
            or not valid_url
            or sha(document["title"].encode()) != hashes["title_sha256"]):
        raise ValueError("PaperDocument and analysis target identity or archive hashes differ")
    rendered = to_markdown(document)
    if markdown is not None and markdown != rendered:
        raise ValueError("Markdown does not match the full PaperDocument projection")
    block_ids = body_ids(document)
    source = {key: document[key] for key in ("title", "source_url", "source_sha256", "verification_basis",
                                             "parser_version", "warnings")}
    source["warnings"] = [w for w in source["warnings"] if not isinstance(w, dict) or not back_matter(w)]
    if not any(b["type"] != "heading" and not back_matter(b) and b["content"].strip()
               for b in document["blocks"]):
        raise ValueError("No analysis body")
    source.update(paper_document_sha256=sha(archived), markdown_sha256=sha(rendered.encode()))
    inputs = {"paper": {"id": paper_id, "version": version}, "source": source,
              "block_ids": block_ids, "paper_markdown": rendered}
    if protocol == V3:
        if (not isinstance(archive_abstract, str) or not archive_abstract.strip()
                or sha(archive_abstract.encode()) != hashes["abstract_sha256"]):
            raise ValueError("V3 requires the pinned archive abstract matching its SHA-256")
        inputs["archive_abstract"] = archive_abstract
    input_hash = sha(canonical_json(inputs).encode())
    inputs["paper"]["input_sha256"] = input_hash
    return L2Request(paper_id, version, input_hash, source["source_sha256"], source["paper_document_sha256"],
                     source["markdown_sha256"], document["parser_version"], frozenset(block_ids),
                     hashes["title_sha256"], hashes["abstract_sha256"], canonical_json(inputs), protocol, prompt_version)


class DuplicateJSONKey(ValueError):
    pass


class NonfiniteJSONNumber(ValueError):
    pass


def reject_nonfinite(_):
    raise NonfiniteJSONNumber("Nonfinite number in model JSON")


def finite_float(raw):
    number = float(raw)
    if not math.isfinite(number):
        reject_nonfinite(raw)
    return number


def unique_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise DuplicateJSONKey("Duplicate keys in model JSON")
    return result


def inspect_response(content, block_ids, protocol=VERSION):
    diagnostics = {"json_valid": None, "schema_valid": None, "core_content_complete": None,
                   "full_validation_passed": None, "citation_total": None, "citation_valid": None, "errors": []}
    if content is None:
        return None, [], diagnostics
    try:
        if not isinstance(content, str):
            raise TypeError
        parsed = json.loads(content, object_pairs_hook=unique_json_object,
                            parse_constant=reject_nonfinite, parse_float=finite_float)
        canonical_json(parsed).encode()  # Reject nonfinite numbers and unpaired Unicode surrogates.
    except (TypeError, ValueError, RecursionError) as error:
        constraint = ("json_duplicate_key" if isinstance(error, DuplicateJSONKey) else
                      "json_nonfinite_number" if isinstance(error, NonfiniteJSONNumber) else "json")
        diagnostics.update(json_valid=False, schema_valid=False, core_content_complete=False,
                           full_validation_passed=False, errors=[{"path": [], "constraint": constraint}])
        return None, [], diagnostics
    schema_errors = list(PROTOCOLS[protocol][1].iter_errors(parsed))
    allowed = SCHEMA_FIELDS[protocol]
    failures = schema_diagnostics(schema_errors, allowed)
    citation_counts, citation_errors = citation_diagnostics(parsed, block_ids, allowed)
    complete, semantic_errors = CONTENT_CHECKS[protocol](parsed, failures) if protocol in CONTENT_CHECKS else (not failures, [])
    diagnostics.update(**citation_counts, json_valid=True, schema_valid=not schema_errors,
                       core_content_complete=complete, errors=[*failures, *semantic_errors, *citation_errors])
    return parsed, schema_errors, diagnostics


def normalize_kind_tags(parsed, errors):
    """Use the existing schema's kind constants, including nested anyOf errors."""
    expected_by_path = {}
    pending = deque(errors)
    while pending:
        error = pending.popleft()
        pending.extend(error.context)
        path = tuple(error.absolute_path)
        if (path and path[-1] == "kind" and error.validator == "const" and isinstance(error.instance, str)
                and error.validator_value in ("Fact", "Analysis", "Recommendation")):
            expected_by_path.setdefault(path, set()).add(error.validator_value)

    changes = []
    for path, expected in expected_by_path.items():
        if len(expected) != 1:
            continue
        parent = parsed
        for part in path[:-1]:
            parent = parent[part]
        before, after = parent["kind"], next(iter(expected))
        parent["kind"] = after
        changes.append({"path": ".".join(map(str, path)), "before": before, "after": after})
    return changes


def validate_response(request, content, *, kind_normalizations=None, diagnostics=None):
    """Validate structure and references, without asserting semantic support from a cited block."""
    parsed, errors, observed = inspect_response(content, request.block_ids, request.protocol)
    if diagnostics is None:
        diagnostics = {}
    diagnostics.update(observed, full_validation_passed=False)
    if not observed["json_valid"]:
        raise ValueError("Invalid L2 model JSON")
    if request.protocol in NORMALIZERS:
        if observed["errors"]:
            issue = observed["errors"][0]
            field_name = ".".join(map(str, issue["path"])) or "root"
            version = request.protocol.rsplit("-", 1)[-1].upper()
            raise ValueError(f"L2 {version} validation at {field_name} ({issue['constraint']})")
        normalized = NORMALIZERS[request.protocol](parsed, request.paper)
        diagnostics["full_validation_passed"] = True
        return normalized
    error = next(iter(errors), None)
    if error is not None and kind_normalizations is not None:
        changes = normalize_kind_tags(parsed, errors)
        kind_normalizations.extend(changes)
        if changes:
            error = next(VALIDATOR.iter_errors(parsed), None)
    if error is not None:
        field = ".".join(map(str, error.absolute_path)) or "root"
        raise ValueError(f"L2 schema violation at {field} ({error.validator})")
    if parsed["paper"] != request.paper or type(parsed["paper"]["version"]) is not int:
        diagnostics["errors"].append({"path": ["paper"], "constraint": "request_identity"})
        raise ValueError("L2 model paper identity, version or input hash does not match")
    for axis in ("relevance", "inspiration"):
        if type(parsed["reassessment"][axis]["score"]) is not int:
            diagnostics["errors"].append({"path": ["reassessment", axis, "score"], "constraint": "json_integer"})
            raise ValueError(f"L2 {axis} must be a JSON integer")
    diagnostics["core_content_complete"] = True
    if observed["citation_total"] != observed["citation_valid"]:
        raise ValueError("L2 response cites a Block ID absent from the model input")
    diagnostics["full_validation_passed"] = True
    return parsed


class ModelCallError(Exception):
    """Future adapters translate provider failures to this exception without response bodies."""


@dataclass(frozen=True)
class ModelReply:
    model: str
    content: str


class LiveModelBackend(ABC):
    """Trusted adapter interface for a later task. This repository supplies no implementation."""

    @abstractmethod
    def generate(self, messages) -> ModelReply:
        """Return a response from the configured real model service or raise ModelCallError."""


@dataclass(frozen=True)
class MockModelBackend:
    """Respond to a single request locally with synthetic data."""
    responder: Callable[[list[dict]], ModelReply]

    def generate(self, messages):
        return self.responder(messages)


@dataclass(frozen=True)
class L2Result:
    request: L2Request
    execution: str
    status: str
    model: str | None
    response_json: str | None = None
    reason: str | None = None
    kind_normalizations: tuple[dict, ...] = ()
    validation: dict = field(default_factory=dict)
    _validated_model_output: str | None = field(default=None, repr=False)

    @property
    def response(self):
        return json.loads(self.response_json) if self.response_json is not None else None

    def to_dict(self):
        return {"status": self.status, "execution": self.execution, "model": self.model, "reason": self.reason,
                "paper": self.request.paper, **protocol_metadata(self.request.protocol, self.request.prompt_version),
                **({"archive_abstract_sha256": self.request.target_abstract_sha256} if self.request.protocol == V3 else {}),
                "l1_rubric_version": L1_PROMPT_VERSION, "l1_rubric_sha256": L1_RUBRIC_SHA256,
                "parser_version": self.request.parser_version,
                "parse_hashes": self.request.parse_hashes, "response": self.response,
                "kind_normalization_count": len(self.kind_normalizations),
                "kind_normalizations": [dict(change) for change in self.kind_normalizations]}


class _LiveL2Result(L2Result):
    """A successful result produced by the trusted live adapter path."""


def is_validated_live(result):
    return isinstance(result, _LiveL2Result) and result.execution == "live" and result.status == "validated"


def run_l2(request, backend):
    """Run exactly one injected call. Mock responses cannot produce a live result."""
    if isinstance(backend, MockModelBackend):
        execution, success = "mock", "mock_validated"
    elif isinstance(backend, LiveModelBackend):
        execution, success = "live", "validated"
    else:
        raise TypeError("Expected an explicit mock backend or a trusted live model adapter")
    try:
        reply = backend.generate(request.messages())
    except ModelCallError:
        return L2Result(request, execution, "failed", None, reason="model_call_failed")
    if (not isinstance(reply, ModelReply) or not isinstance(reply.model, str) or not reply.model.strip()):
        return L2Result(request, execution, "failed", None, reason="invalid_model_metadata")
    kind_normalizations, diagnostics = [], {}
    try:
        validated = validate_response(request, reply.content, kind_normalizations=kind_normalizations, diagnostics=diagnostics)
    except ValueError as error:
        return L2Result(request, execution, "failed", reply.model, reason=str(error),
                        kind_normalizations=tuple(kind_normalizations), validation=diagnostics)
    result_type = _LiveL2Result if execution == "live" else L2Result
    return result_type(request, execution, success, reply.model, response_json=canonical_json(validated),
                       kind_normalizations=tuple(kind_normalizations), validation=diagnostics,
                       _validated_model_output=reply.content if request.protocol in NORMALIZERS else None)


def compare_reassessment(result, l1):
    """Retain the recorded L1 fields and compute L2 category and score changes separately."""
    reviewed = result.response["reassessment"]
    scores = {axis: reviewed[axis]["score"] for axis in ("relevance", "inspiration")}
    category, decision = classify({**scores, "excluded": reviewed["excluded"], "uncertain": reviewed["uncertain"]})
    original = None
    if screening_status(l1) == "valid" and all(isinstance(l1.get(field), str) for field in ("id", "title")):
        old_id, embedded = normalize_id(l1["id"])
        if (old_id == result.request.paper_id and l1.get("version", embedded) in {None, result.request.version}
                and sha(l1["title"].encode()) == result.request.target_title_sha256):
            original = deepcopy(l1)
    delta = {axis: value - original[axis] if original is not None and original.get(axis) is not None else None
             for axis, value in scores.items()}
    return {"l1": original, "l2": {**reviewed, "category": category, "decision": decision,
                                    "recommended": category in {"A", "B"}},
            "score_delta": delta, "category_changed": category != original["category"] if original else None}


def completion_details(result):
    metadata = protocol_metadata(result.request.protocol, result.request.prompt_version)
    if result.request.protocol == VERSION:
        # Match states recorded before model-output and saved-schema versions were split.
        del metadata["model_output_schema_version"], metadata["adapter_version"]
    return {**result.request.parse_hashes, "input_sha256": result.request.input_sha256,
            "analysis_sha256": sha(result.response_json.encode()), "model": result.model,
            **metadata, "parser_version": result.request.parser_version}


def matching_completion(record, result):
    """Find a persisted completion for the exact input and result, including prior L2 successes."""
    for previous in (record.get("last_success") or {}, *record.get("success_history", ())):
        if (previous.get("status") == "l2_completed" and previous.get("execution") == "live"
                and previous.get("content_hashes") == result.request.content_hashes
                and all(previous.get(key) == value for key, value in completion_details(result).items())):
            return True
    return False


def validate_saved_result(result):
    """Recheck the wire response and binding before trusting a normalized result."""
    if result.request.protocol in NORMALIZERS:
        if canonical_json(validate_response(result.request, result._validated_model_output)) != result.response_json:
            raise ValueError("Normalized L2 result diverges from its validated model output or request")
    else:
        validate_response(result.request, result.response_json)


def record_l2_completion(state, result, *, observed_at=None):
    """Commit a validated live result only against matching, persisted parse evidence."""
    if not is_validated_live(result):
        raise ValueError("Only validated live results may record l2_completed")
    validate_saved_result(result)
    validate_analysis_state(state)
    request = result.request
    record = state["records"].get(analysis_key(request.paper_id, request.version), {})
    if matching_completion(record, result):
        return
    history = [record.get("last_success") or {}, record.get("latest_attempt") or {}, *record.get("success_history", ())]
    if not any(previous.get("status") in {"parsed", "l2_completed"}
               and previous.get("content_hashes") == request.content_hashes
               and all(previous.get(key) == value for key, value in request.parse_hashes.items()) for previous in history):
        raise ValueError("L2 completion requires matching parsed body, PaperDocument and Markdown hashes")
    previous = record.get("last_success")
    entry = {"status": "l2_completed", "execution": "live", "observed_at": observed_at,
             "content_hashes": request.content_hashes, **completion_details(result)}
    record["latest_attempt"] = entry
    if previous:
        record.setdefault("success_history", []).append(previous)
    if not previous or previous["status"] != "l3_completed":
        record["last_success"] = entry
    else:
        record["success_history"].append(entry)
