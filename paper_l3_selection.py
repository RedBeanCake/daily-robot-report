"""Select L3 candidates after L2, keeping mock scheduling separate from live scheduling."""
from collections import Counter

from paper_analysis_scheduler import PLAN_SCHEMA, analysis_key, validate_analysis_state
from paper_l2_analysis import compare_reassessment, is_validated_live, matching_completion, validate_response
from paper_priority import rank

SCHEMA_VERSION = "paper-l3-selection-v1"
QUOTAS = {"A": 4, "B": 1}


def eligible_results(plan_rows, results, mock, state):
    comparison, rejected, seen = {}, {}, set()
    for result in results:
        request = result.request
        key = analysis_key(request.paper_id, request.version)
        if key in seen:
            raise ValueError(f"Duplicate L2 result for {key}")
        seen.add(key)
        if key not in plan_rows:
            rejected[key] = "outside_plan"
            continue
        row, order = plan_rows[key]
        if request.content_hashes != row["content_hashes"]:
            rejected[key] = "archive_hash_mismatch"
        elif result.execution != ("mock" if mock else "live"):
            rejected[key] = "execution_mode_mismatch"
        elif (result.status != "mock_validated" if mock else not is_validated_live(result)):
            rejected[key] = "l2_failed_or_incomplete"
        else:
            try:
                validate_response(request, result.response_json)
            except ValueError:
                rejected[key] = "invalid_l2_response"
                continue
            if not mock and not matching_completion(state["records"].get(key, {}), result):
                rejected[key] = "live_l2_completion_not_recorded"
                continue
            review = compare_reassessment(result, row.get("screening"))
            reassessed = review["l2"]
            stable_position = row.get("c6_input_order")
            comparison[key] = {"id": row["id"], "version": row["version"], "input_sha256": request.input_sha256,
                               "screening_status": "valid", "comparison": review,
                               "screening": {**reassessed, "relevance": reassessed["relevance"]["score"],
                                             "inspiration": reassessed["inspiration"]["score"]},
                               "attention_level": row.get("attention_level", 0), "resource_level": row.get("resource_level", 0),
                               "input_order": stable_position if type(stable_position) is int else order}
    return comparison, rejected


def automatic_selection(comparison):
    rows = comparison.values()
    pools = {category: rank(rows, category, ("attention_level", "resource_level")) for category in QUOTAS}
    selected = []
    for category, other in (("A", "B"), ("B", "A")):
        quota = QUOTAS[category]
        unfilled_other = max(0, QUOTAS[other] - len(pools[other]))
        selected.extend(selection_entry(row, source="automatic", quota=category if index < quota else other)
                        for index, row in enumerate(pools[category][:quota + unfilled_other]))
    return selected


def selection_entry(row, *, source, quota=None, reason=None):
    score = row["screening"]
    return {"id": row["id"], "version": row["version"], "source": source,
            "allocated_quota": quota, "category": score["category"], "decision": score["decision"],
            "relevance": score["relevance"], "inspiration": score["inspiration"],
            "attention_level": row["attention_level"], "resource_level": row["resource_level"],
            "input_sha256": row["input_sha256"], "manual_reason": reason}


def manual_selection(manual, plan_rows, comparison, automatic):
    already_selected = {analysis_key(row["id"], row["version"]) for row in automatic}
    selected, notes, seen = [], [], set()
    for request in manual:
        if (not isinstance(request, dict) or not isinstance(request.get("id"), str)
                or type(request.get("version")) is not int or not isinstance(request.get("reason"), str)
                or not request["reason"].strip()):
            raise ValueError("Manual L3 requests require id, version and a reason")
        key = analysis_key(request["id"], request["version"])
        if key not in plan_rows:
            raise ValueError(f"Manual L3 request outside the L2 plan for {key}")
        if key in seen:
            continue
        seen.add(key)
        status = ("already_selected_automatically" if key in already_selected
                  else "selected" if key in comparison else "pending_valid_l2")
        notes.append({"id": request["id"], "version": request["version"], "reason": request["reason"], "status": status})
        if status == "selected":
            selected.append(selection_entry(comparison[key], source="manual", reason=request["reason"]))
    return selected, notes


def select_l3(plan, results, *, manual=(), mock=False, state=None):
    """Select from the daily plan after L2 validation. Never consult the original L3 preview."""
    if plan.get("schema_version") != PLAN_SCHEMA or "l2" not in plan:
        raise ValueError("Expected an existing paper analysis plan")
    if state is not None:
        validate_analysis_state(state)
    plan_rows = {analysis_key(row["id"], row["version"]): (row, order) for order, row in enumerate(plan["l2"])}
    if len({row["id"] for row in plan["l2"]}) != len(plan["l2"]):
        raise ValueError("Each paper may occur only once in the L2 plan")
    comparison, rejected = eligible_results(plan_rows, results, mock, state or {"records": {}})
    automatic = automatic_selection(comparison)
    manual_selected, manual_notes = manual_selection(manual, plan_rows, comparison, automatic)
    allocations = Counter(row["allocated_quota"] for row in automatic)
    return {"schema_version": SCHEMA_VERSION, "analysis_date": plan.get("analysis_date"),
            "execution": "mock" if mock else "live", "automatic_quota": dict(QUOTAS),
            "automatic_unused": {category: quota - allocations[category] for category, quota in QUOTAS.items()},
            "automatic": automatic, "manual": manual_selected, "manual_requests": manual_notes,
            "manual_cost": {"additional_slots": len(manual_selected), "model_requests_in_selection": 0,
                            "l3_execution": "not_started", "l3_tokens": None, "l3_monetary_cost": None},
            "reassessments": {key: comparison[key]["comparison"] for key in plan_rows if key in comparison},
            "not_eligible": {key: rejected.get(key, "missing_l2_result") for key in plan_rows if key not in comparison},
            "outside_plan": sorted(rejected.keys() - plan_rows.keys())}
