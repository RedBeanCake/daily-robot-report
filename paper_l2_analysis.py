"""Prepare and validate one full-paper L2 analysis without a configured model service."""
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from arxiv_collector import normalize_id
from paper_analysis_scheduler import analysis_key, hashes_valid, validate_analysis_state
from paper_document import document_bytes, to_markdown
from paper_filter_v3 import PROMPT_PATH as L1_PROMPT_PATH, PROMPT_VERSION as L1_PROMPT_VERSION, classify
from paper_fulltext_structure import official_html_identity
from paper_priority import screening_status
from paper_signal_history import sha

VERSION = "paper-l2-analysis-v1"
ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "schemas" / f"{VERSION}.json").read_bytes())
VALIDATOR = Draft202012Validator(SCHEMA)
RUBRIC_HEADINGS = ("# 1. Research Interests", "# 2. Hard Exclusion Rules", "# 3. Conditional Research Areas",
                   "# 4. Research Relevance", "# 5. Technical Inspiration", "# 6. Contribution Extraction")


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def load_prompt():
    """Reuse the active L1 rubric, changing only references to its abstract-only input."""
    template = (ROOT / "prompts" / f"{VERSION}.md").read_text(encoding="utf-8")
    source = L1_PROMPT_PATH.read_text(encoding="utf-8")
    rubric_positions = [source.index("\n" + heading + "\n") for heading in RUBRIC_HEADINGS]
    if rubric_positions != sorted(rubric_positions):
        raise ValueError("Unexpected L1 rubric structure")
    rubric = source[rubric_positions[0]:rubric_positions[-1]].strip()
    rubric = rubric.replace("如果摘要不足以确定", "如果全文证据不足以确定").replace("必须以摘要中的实际内容", "必须以全文中的实际内容")
    system = template.replace("{{L1_RUBRIC}}", rubric).replace("{{RESPONSE_SCHEMA}}", canonical_json(SCHEMA))
    return system, sha(source.encode())


SYSTEM_PROMPT, L1_RUBRIC_SHA256 = load_prompt()
SYSTEM_PROMPT_SHA256 = sha(SYSTEM_PROMPT.encode())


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
        return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": self.user_message}]


def prepare_l2(document, target, *, markdown=None):
    """Bind a verified PaperDocument to the planned ID, version and archive title."""
    archived = document_bytes(document)
    paper_id, version = target["id"], target["version"]
    hashes = target.get("content_hashes")
    if (not hashes_valid(hashes) or type(version) is not int
            or (document["arxiv_id"], document["arxiv_version"]) != (paper_id, version)
            or official_html_identity(document["source_url"]) != (paper_id, version)
            or sha(document["title"].encode()) != hashes["title_sha256"]):
        raise ValueError("PaperDocument and analysis target identity or archive hashes differ")
    rendered = to_markdown(document)
    if markdown is not None and markdown != rendered:
        raise ValueError("Markdown does not match the full PaperDocument projection")
    block_ids = [block["block_id"] for block in document["blocks"] if block["type"] != "reference"]
    source = {key: document[key] for key in ("title", "source_url", "source_sha256", "verification_basis",
                                             "parser_version", "warnings")}
    source.update(paper_document_sha256=sha(archived), markdown_sha256=sha(rendered.encode()))
    inputs = {"paper": {"id": paper_id, "version": version}, "source": source,
              "block_ids": block_ids, "paper_markdown": rendered}
    input_hash = sha(canonical_json(inputs).encode())
    inputs["paper"]["input_sha256"] = input_hash
    return L2Request(paper_id, version, input_hash, source["source_sha256"], source["paper_document_sha256"],
                     source["markdown_sha256"], document["parser_version"], frozenset(block_ids),
                     hashes["title_sha256"], hashes["abstract_sha256"], canonical_json(inputs))


def unique_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate keys in model JSON")
    return result


def evidence_lists(value):
    if isinstance(value, dict):
        if "block_ids" in value:
            yield value["block_ids"]
        for child in value.values():
            yield from evidence_lists(child)
    elif isinstance(value, list):
        for child in value:
            yield from evidence_lists(child)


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


def validate_response(request, content, *, kind_normalizations=None):
    """Validate structure and references, without asserting semantic support from a cited block."""
    if not isinstance(content, str):
        raise ValueError("L2 model response must be JSON text")
    try:
        parsed = json.loads(content, object_pairs_hook=unique_json_object)
        canonical_json(parsed)  # Reject NaN, infinities and overflowing JSON numbers.
    except (ValueError, RecursionError):
        raise ValueError("Invalid L2 model JSON") from None
    errors = VALIDATOR.iter_errors(parsed)
    error = next(errors, None)
    if error is not None and kind_normalizations is not None:
        changes = normalize_kind_tags(parsed, [error, *errors])
        kind_normalizations.extend(changes)
        if changes:
            error = next(VALIDATOR.iter_errors(parsed), None)
    if error is not None:
        field = ".".join(map(str, error.absolute_path)) or "root"
        raise ValueError(f"L2 schema violation at {field} ({error.validator})")
    if parsed["paper"] != request.paper or type(parsed["paper"]["version"]) is not int:
        raise ValueError("L2 model paper identity, version or input hash does not match")
    for axis in ("relevance", "inspiration"):
        if type(parsed["reassessment"][axis]["score"]) is not int:
            raise ValueError(f"L2 {axis} must be a JSON integer")
    if any(not request.block_ids.issuperset(ids) for ids in evidence_lists(parsed)):
        raise ValueError("L2 response cites a Block ID absent from the model input")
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

    @property
    def response(self):
        return json.loads(self.response_json) if self.response_json is not None else None

    def to_dict(self):
        return {"status": self.status, "execution": self.execution, "model": self.model, "reason": self.reason,
                "paper": self.request.paper, "prompt_version": VERSION, "prompt_sha256": SYSTEM_PROMPT_SHA256,
                "l1_rubric_version": L1_PROMPT_VERSION, "l1_rubric_sha256": L1_RUBRIC_SHA256,
                "schema_version": VERSION, "parser_version": self.request.parser_version,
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
    kind_normalizations = []
    try:
        validated = validate_response(request, reply.content, kind_normalizations=kind_normalizations)
    except ValueError as error:
        return L2Result(request, execution, "failed", reply.model, reason=str(error),
                        kind_normalizations=tuple(kind_normalizations))
    result_type = _LiveL2Result if execution == "live" else L2Result
    return result_type(request, execution, success, reply.model, response_json=canonical_json(validated),
                       kind_normalizations=tuple(kind_normalizations))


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
    return {**result.request.parse_hashes, "input_sha256": result.request.input_sha256,
            "analysis_sha256": sha(result.response_json.encode()), "model": result.model, "prompt_version": VERSION,
            "prompt_sha256": SYSTEM_PROMPT_SHA256, "schema_version": VERSION, "parser_version": result.request.parser_version}


def matching_completion(record, result):
    """Find a persisted completion for the exact input and result, including prior L2 successes."""
    for previous in (record.get("last_success") or {}, *record.get("success_history", ())):
        if (previous.get("status") == "l2_completed" and previous.get("execution") == "live"
                and previous.get("content_hashes") == result.request.content_hashes
                and all(previous.get(key) == value for key, value in completion_details(result).items())):
            return True
    return False


def record_l2_completion(state, result, *, observed_at=None):
    """Commit a validated live result only against matching, persisted parse evidence."""
    if not is_validated_live(result):
        raise ValueError("Only validated live results may record l2_completed")
    validate_response(result.request, result.response_json)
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
