"""Validation, classification, and reporting for the v3.0 abstract experiment."""

from collections import Counter
import json
from pathlib import Path
import re

PROMPT_VERSION = "paper-filter-v3.0.1"
PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / f"{PROMPT_VERSION}.md"
HAN = re.compile(r"[\u3400-\u9fff]")
TEXT_FIELDS = (
    "title_zh", "topic", "contribution", "inspiration_reason", "exclude_reason", "uncertainty_reason",
)
FIELDS = {"index", "relevance", "inspiration", "excluded", "uncertain", *TEXT_FIELDS}

SCORE_FIELDS = ("relevance", "inspiration")
EMPTY_REASONS = {"", "-", "--", "—", "–", "n/a", "na", "none", "null", "无", "不适用", "无排除原因", "未排除"}
MAX_DIAGNOSTICS = 20


def empty_reason(value):
    return value.strip().casefold() in EMPTY_REASONS


class ValidationError(ValueError):
    """Expose the failing field without retaining arbitrary response text."""

    def __init__(self, message, field, value=None, *, index=None):
        super().__init__(message)
        self.diagnostic = {"field": field, "value_type": type(value).__name__}
        if index is not None:
            self.diagnostic["index"] = index
        if value is None or type(value) is bool:
            self.diagnostic["raw_value"] = value
        elif type(value) in (int, float) and -100 <= value <= 100:
            self.diagnostic["raw_value"] = value
        elif isinstance(value, str):
            self.diagnostic["length"] = len(value)
            if field == "exclude_reason" and empty_reason(value):
                self.diagnostic["placeholder"] = value.strip().casefold()
        elif isinstance(value, (list, dict)):
            self.diagnostic["length"] = len(value)


def classify(evaluation):
    if evaluation["excluded"]:
        return "D", "hard_excluded"
    if evaluation["relevance"] >= 4:
        return "A", "core_relevant"
    if evaluation["inspiration"] >= 4:
        return "B", "technical_inspiration"
    if evaluation["relevance"] >= 3 or evaluation["inspiration"] >= 3 or evaluation["uncertain"]:
        return "C", "general_or_uncertain"
    return "D", "low_priority"


def validate_response(content, size):
    if not isinstance(content, str):
        raise ValidationError("missing JSON response text", "response", content)
    try:
        data = json.loads(content)
    except (ValueError, RecursionError) as error:
        # Keep parser location and size, rather than an excerpt of the response.
        location = f" at character {error.pos}" if isinstance(error, json.JSONDecodeError) else ""
        raise ValidationError(f"invalid JSON{location}", "response", content) from None
    if not isinstance(data, dict) or set(data) != {"papers"} or not isinstance(data["papers"], list):
        raise ValidationError("expected an object with a papers array", "papers", data)
    results = {}
    for row in data["papers"]:
        if not isinstance(row, dict):
            raise ValidationError("expected a paper object", "paper", row)
        if missing_fields := FIELDS - row.keys():
            field = min(missing_fields)
            raise ValidationError(f"missing paper field: {field}", field)
        if row.keys() - FIELDS:
            raise ValidationError("unexpected paper fields", "paper", row)
        index = row["index"]
        if type(index) is not int or not 1 <= index <= size:
            raise ValidationError(f"index outside 1..{size} or not an integer", "index", index)
        if index in results:
            raise ValidationError(f"duplicate index {index}", "index", index, index=index)
        for field in TEXT_FIELDS:
            if not isinstance(row[field], str):
                raise ValidationError(f"index {index}: {field} must be a string", field, row[field], index=index)
        for field in ("title_zh", "contribution"):
            if not HAN.search(row[field]):
                raise ValidationError(f"index {index}: expected Chinese text in {field}", field, row[field], index=index)
        if not row["topic"].strip():
            raise ValidationError(f"index {index}: topic must be nonempty", "topic", row["topic"], index=index)

        for field in ("excluded", "uncertain"):
            if type(row[field]) is not bool:
                raise ValidationError(f"index {index}: {field} must be a boolean", field, row[field], index=index)
        excluded, uncertain = row["excluded"], row["uncertain"]
        for field in SCORE_FIELDS:
            score = row[field]
            if excluded and score is None:
                continue
            if type(score) is not int or not 0 <= score <= 5:
                allowed = "null or an integer in [0, 5]" if excluded else "an integer in [0, 5]"
                raise ValidationError(f"index {index}: {field} must be {allowed}", field, score, index=index)

        reason = row["exclude_reason"]
        if excluded and empty_reason(reason):
            raise ValidationError(f"index {index}: exclusion requires a substantive exclude_reason",
                                  "exclude_reason", reason, index=index)
        if not excluded:
            if not empty_reason(reason):
                raise ValidationError(f"index {index}: excluded=false conflicts with a substantive exclude_reason",
                                      "exclude_reason", reason, index=index)
            if row["inspiration"] >= 4 and not row["inspiration_reason"].strip():
                raise ValidationError(f"index {index}: high inspiration requires an inspiration reason",
                                      "inspiration_reason", row["inspiration_reason"], index=index)
        reason = row["uncertainty_reason"]
        if (uncertain and not reason.strip()) or (not uncertain and reason != ""):
            raise ValidationError(f"index {index}: uncertainty_reason must match uncertain",
                                  "uncertainty_reason", reason, index=index)

        evaluation = {key: value.strip() if isinstance(value, str) else value for key, value in row.items()}
        normalized = []
        if excluded:
            for field in SCORE_FIELDS:
                if evaluation[field] is not None:
                    evaluation[field] = None
                    normalized.append(field)
        elif row["exclude_reason"] != "":
            evaluation["exclude_reason"] = ""
            normalized.append("exclude_reason")
        if normalized:
            evaluation["normalized_fields"] = normalized

        category, decision = classify(evaluation)
        results[index] = {**evaluation, "category": category, "decision": decision,
                          "recommended": category in ("A", "B")}
    missing = sorted(set(range(1, size + 1)) - results.keys())
    if missing:
        sample = ", ".join(map(str, missing[:10]))
        raise ValidationError(f"missing indices ({len(missing)}): {sample}", "index", missing)
    return results


def score_stats(records):
    successes = [paper for paper in records if paper["status"] == "success"]
    categories = Counter(paper["category"] for paper in successes)
    decisions = Counter(paper["decision"] for paper in successes)
    normalized = Counter(field for paper in successes for field in paper.get("normalized_fields", ()))
    stats = {
        "normalizations": {field: normalized[field] for field in (*SCORE_FIELDS, "exclude_reason")},
        "normalized_papers": sum("normalized_fields" in paper for paper in successes),
        "category_counts": {category: categories[category] for category in "ABCD"},
        "hard_excluded": decisions["hard_excluded"],
        "low_priority": decisions["low_priority"],
        "uncertain": sum(paper["uncertain"] for paper in successes),
    }
    for field in ("relevance", "inspiration"):
        scores = Counter(paper[field] for paper in successes)
        stats[f"{field}_distribution"] = {str(score): scores[score] for score in range(6)}
    return stats
