"""Read-only five-paper L2 model comparison, with an estimated USD reservation cap."""
import json
import os
import random
import secrets
import time
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

from openai import OpenAI
from arxiv_collector import ARCHIVE
from paper_fulltext_fetch import acquire, private_cache
from paper_l2_analysis import canonical_json
from paper_l2_model_experiment import folded, key, safe_to_publish
from paper_library import SINGLE, digest, report_valid, valid_source
from scripts.library_daily import metadata, prepare
import paper_l2_v61 as single

IDS = ("2612.31345", "2612.30283", "2612.30630", "2612.29867", "2612.30834")
RATES = {"gpt-6-luna": (D("0.10"), D("0.50")), "gpt-6.2-sol": (D("2"), D("10"))}
CAP = 32768
LIMIT = D("1.50")
MILLION = D(1000000)


def cost(model, input_tokens, output_tokens):
    a, b = RATES[model]
    # Short-context rates; the caller rejects >272K conservative input projection.
    return (a * input_tokens + b * output_tokens) / MILLION


def run():
    tmp = Path(os.environ["RUNNER_TEMP"])
    out = tmp / "ohana-openai-trial"
    out.mkdir(exist_ok=False)
    private = private_cache(tmp / "library-private")
    root = Path("library")
    lib = SimpleNamespace(root=root)
    rows = {r["id"]: r for r in json.loads((root / "records/2026-12-21.json").read_bytes())}
    targets = []
    for pid in IDS:
        r = rows[pid]
        if r["status"] != "complete" or r["version"] != 1 or not report_valid(lib, r) or not valid_source(lib, r):
            raise ValueError("Historical control invalid")
        p = metadata(r, ARCHIVE)
        if not p:
            raise ValueError("Archive mismatch")
        targets.append({**r, "expected_abstract": p["abstract"], "parse_selection_reason": r["reason"], "planned_l3": False})
    # The current and original Qwen prompt digest are verified per paper.
    acquired = acquire(targets, cache_dir=private, require_local_body=True)
    rng = random.Random(secrets.randbits(128))
    mapping = {}
    metrics = []
    review = ["# Ohana L2 盲测：五篇论文", ""]
    spent = D(0)

    def checkpoint():
        (out / "review.md").write_text("\n".join(review), encoding="utf-8")
        (out / "metrics.json").write_text(json.dumps({"estimated_usd": str(spent), "limit_usd": str(LIMIT), "trials": metrics}, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / "mapping.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")

    checkpoint()
    secret = os.environ["OPENAI_API_KEY"]
    client = OpenAI(api_key=secret, max_retries=0, timeout=420)
    for idx, (target, item) in enumerate(zip(targets, acquired["results"], strict=True)):
        pid = target["id"]
        r = rows[pid]
        try:
            request = prepare(target, item, private)
        except (ValueError, KeyError, TypeError, OSError, RecursionError):
            request = None
        if request is None:
            metrics.append({"id": pid, "status": "input_unavailable"})
            checkpoint()
            if idx == 0:
                break
            continue
        matched = (request.input_sha256 == r["input_sha256"] and request.parse_hashes == r["parse_hashes"]
                   and r["first_key"] == digest([key(r), r["content_hashes"], SINGLE]))
        # Never imply strict historical parity if either prompt or input changed.
        messages = request.messages()
        messages[0]["content"] = single.SYSTEM
        size_bound = len(canonical_json(messages).encode("utf-8")) + 256
        versions = [("qwen3.8-flash (saved)", (root / "reports" / r["report"]).read_text(encoding="utf-8"))]
        if size_bound > 272000:
            metrics.append({"id": pid, "status": "input_bound_too_large"})
            checkpoint()
            if idx == 0:
                break
            continue
        failed = False
        for model in RATES:
            reservation = cost(model, size_bound, CAP)
            if spent + reservation > LIMIT:
                metrics.append({"id": pid, "model": model, "status": "budget_deferred"})
                failed = True
                break
            started = time.monotonic()
            # Charge reservation on unknown response. No retry or fallback.
            try:
                response = client.chat.completions.create(
                    model=model, messages=messages, response_format={"type": "json_object"},
                    max_completion_tokens=CAP, reasoning_effort="low")
            except Exception as exc:
                spent += reservation
                metrics.append({"id": pid, "model": model, "status": "request_failed", "error_type": type(exc).__name__})
                failed = True
                break
            elapsed = round(time.monotonic() - started, 2)
            u = response.usage
            fee = cost(model, u.prompt_tokens, u.completion_tokens) if u else reservation
            spent += fee
            content = response.choices[0].message.content if (response.model == model or response.model.startswith(model + "-")) and response.choices[0].finish_reason == "stop" else None
            record = single.inspect(content, request)
            source = record.get("response")
            text = None
            if source and secret not in canonical_json(source):
                inputs = json.loads(request.user_message)
                if safe_to_publish(source, folded(inputs["paper_markdown"] + "\n\n" + inputs["archive_abstract"])):
                    rendered = single.render(source, target)
                    if secret not in rendered:
                        text = rendered
            metrics.append({"id": pid, "model": model, "returned_model": response.model, "same_historical_input_and_prompt": matched,
                            "status": record["content_status"] if text else "unusable", "seconds": elapsed,
                            "input_tokens": u.prompt_tokens if u else None, "output_tokens": u.completion_tokens if u else None,
                            "estimated_usd": str(fee), "finish": response.choices[0].finish_reason,
                            "references_valid": record.get("references_valid"), "diagnostics": record["diagnostics"][:20]})
            if text is not None:
                versions.append((model, text))
            else:
                failed = True
        rng.shuffle(versions)
        review.extend(["", f"## {pid} · {r['title']}", "", ("输入及提示词与历史记录匹配。" if matched else "历史 Qwen 为生产参考；本次两种 GPT 的输入一致，但与旧版 Qwen 的输入或提示词哈希不一致。")])
        mapping[pid] = {}
        for number, (model, text) in enumerate(versions, 1):
            label = chr(64 + number)
            mapping[pid][label] = model
            review.extend(["", f"### 版本 {label}", "", text, ""])
        checkpoint()
        if failed and idx == 0:
            break
    print("Trial finished; estimated USD:", spent, "recorded trials:", len(metrics))


if __name__ == "__main__":
    run()
