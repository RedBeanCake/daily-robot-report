"""Validation, classification, and reporting for the v3.0 abstract experiment."""

from collections import Counter
import json
from pathlib import Path
import re

PROMPT_VERSION = "paper-filter-v3.0"
PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / f"{PROMPT_VERSION}.md"
HAN = re.compile(r"[\u3400-\u9fff]")
TEXT_FIELDS = (
    "title_zh", "topic", "contribution", "inspiration_reason", "exclude_reason", "uncertainty_reason",
)
FIELDS = {"index", "relevance", "inspiration", "excluded", "uncertain", *TEXT_FIELDS}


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
        raise ValueError("missing JSON response text")
    data = json.loads(content)
    if not isinstance(data, dict) or set(data) != {"papers"} or not isinstance(data["papers"], list):
        raise ValueError("expected an object with a papers array")
    results = {}
    for row in data["papers"]:
        if not isinstance(row, dict) or row.keys() != FIELDS:
            raise ValueError("expected exactly the v3.0 paper fields")
        index = row["index"]
        if type(index) is not int or not 1 <= index <= size:
            raise ValueError(f"index outside 1..{size} or not an integer")
        if index in results:
            raise ValueError(f"duplicate index {index}")
        for field in TEXT_FIELDS:
            if not isinstance(row[field], str):
                raise ValueError(f"index {index}: {field} must be a string")
        if not HAN.search(row["title_zh"]) or not HAN.search(row["contribution"]):
            raise ValueError(f"index {index}: expected a Chinese title and contribution")
        if not row["topic"].strip():
            raise ValueError(f"index {index}: topic must be nonempty")
        excluded, uncertain = row["excluded"], row["uncertain"]
        if type(excluded) is not bool or type(uncertain) is not bool:
            raise ValueError(f"index {index}: excluded and uncertain must be booleans")
        if excluded:
            if row["relevance"] is not None or row["inspiration"] is not None or not row["exclude_reason"].strip():
                raise ValueError(f"index {index}: exclusion requires null scores and an exclusion reason")
        else:
            for field in ("relevance", "inspiration"):
                if type(row[field]) is not int or not 0 <= row[field] <= 5:
                    raise ValueError(f"index {index}: {field} must be an integer in [0, 5]")
            if row["exclude_reason"] != "":
                raise ValueError(f"index {index}: exclude_reason must be empty for a non-excluded paper")
            if row["inspiration"] >= 4 and not row["inspiration_reason"].strip():
                raise ValueError(f"index {index}: high inspiration requires an inspiration reason")
        if (uncertain and not row["uncertainty_reason"].strip()) or (not uncertain and row["uncertainty_reason"] != ""):
            raise ValueError(f"index {index}: uncertainty_reason must match uncertain")

        evaluation = {key: value.strip() if isinstance(value, str) else value for key, value in row.items()}
        category, decision = classify(evaluation)
        results[index] = {**evaluation, "category": category, "decision": decision,
                          "recommended": category in ("A", "B")}
    missing = sorted(set(range(1, size + 1)) - results.keys())
    if missing:
        raise ValueError(f"missing indices: {missing}")
    return results


def score_stats(records):
    successes = [paper for paper in records if paper["status"] == "success"]
    categories = Counter(paper["category"] for paper in successes)
    decisions = Counter(paper["decision"] for paper in successes)
    stats = {
        "category_counts": {category: categories[category] for category in "ABCD"},
        "hard_excluded": decisions["hard_excluded"],
        "low_priority": decisions["low_priority"],
        "uncertain": sum(paper["uncertain"] for paper in successes),
    }
    for field in ("relevance", "inspiration"):
        scores = Counter(paper[field] for paper in successes)
        stats[f"{field}_distribution"] = {str(score): scores[score] for score in range(6)}
    return stats
