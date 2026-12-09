"""Score archived arXiv papers with batch-local indices and save complete run records."""

import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
import time
from uuid import uuid4

from arxiv_collector import ARCHIVE, ordered_candidates
import paper_filter_v3

STRATEGIES = ("v2.1", "v3.0")
THINKING_MODES = ("default", "true", "false")
PROMPT_VERSION = "paper-filter-v2.1"
HAN = re.compile(r"[\u3400-\u9fff]")
PROMPT = """你是一个专注于【大模型具身智能】的顶级研究员。请根据标题和摘要给每篇论文打 1—10 分。

✅ 必须保留（相关度 7-10 分）：
1. Agent、Harness、RSI、自进化等。
2. VLA (Vision-Language-Action)、WAM (World-Action-Model)、World Models (世界模型)、World Modeling、视频生成。
3. World-Action Model、Video-Action Model、Diffusion Policy。
4. 具身 Scaling Laws、跨具身数据集、多模态融合注意力。

🛑 需要剔除（评为 1-6 分）：
1. 经典控制(PID, MPC)、硬件/软体/步态研究。
2. 传统导航、路径规划(A*, RRT)、SLAM、传感器标定。
3. 垂直场景：深海、巡检、无人机/车、攀爬、医疗/手术机器人。
4. 经典视觉：单纯的人体姿态识别、纯 3D 重建(NeRF/GS)、单纯触觉。
5. 多智能体协同/集群 (Swarm)、离散任务调度。

📏 打分标准：
- 9-10 分：核心命题就是上述保留方向，且有新方法或新数据集。
- 7-8 分：属于保留方向，但为增量改进或纯评测/综述。
- 1-6 分：未达到保留标准。

仅返回 JSON 对象，顶层只含 papers 数组。每篇输入都必须恰好返回一条评价，
包括低分论文。每条包含输入的 index（整数）、score（1—10 的整数）和 reason（简洁中文判断理由）。
score 达到 {threshold} 分时还必须提供 title_zh（中文标题）。其余论文可以省略 title_zh。
不要生成 arXiv ID 或英文标题。答复前核对每个 index 对应的论文内容，并检查是否覆盖全部输入。

待处理数据：
"""


@dataclass(frozen=True)
class FilterConfig:
    model: str = "qwen3.7-flash"
    batch_size: int = 40
    temperature: float | None = None
    recommendation_threshold: int = 8
    max_retries: int = 2
    max_api_requests: int | None = None
    max_runtime_seconds: float | None = None
    enable_thinking: str = "default"
    thinking_budget: int | None = None
    request_timeout_seconds: float = 90
    strategy: str = "v2.1"
    max_workers: int = 1

    def __post_init__(self):
        if type(self.max_workers) is not int or not 1 <= self.max_workers <= 10:
            raise ValueError("max_workers must be an integer in [1, 10]")
        if self.strategy not in STRATEGIES:
            raise ValueError("strategy must be v2.1 or v3.0")
        if not self.model.strip() or self.batch_size < 1 or self.max_retries < 0:
            raise ValueError("model is required, batch_size must be positive, and max_retries cannot be negative")
        if not 1 <= self.recommendation_threshold <= 10:
            raise ValueError("recommendation_threshold must be in [1, 10]")
        if self.temperature is not None and (
            not math.isfinite(self.temperature) or not 0 <= self.temperature <= 2
        ):
            raise ValueError("temperature must be in [0, 2]")

        if self.max_api_requests is not None and self.max_api_requests < 1:
            raise ValueError("max_api_requests must be positive")
        if self.max_runtime_seconds is not None and (
            not math.isfinite(self.max_runtime_seconds) or self.max_runtime_seconds <= 0
        ):
            raise ValueError("max_runtime_seconds must be finite and positive")

        if self.enable_thinking not in THINKING_MODES:
            raise ValueError("enable_thinking must be default, true, or false")
        if self.thinking_budget is not None:
            if type(self.thinking_budget) is not int or self.thinking_budget <= 0:
                raise ValueError("thinking_budget must be a positive integer")
            if self.enable_thinking == "false":
                raise ValueError("thinking_budget requires thinking to be enabled or left at default")
        if (type(self.request_timeout_seconds) not in (int, float)
                or not math.isfinite(self.request_timeout_seconds) or self.request_timeout_seconds <= 0):
            raise ValueError("request_timeout_seconds must be finite and positive")


def load_candidates(path):
    """Read archived candidates using the same ordering as production, without its state."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ordered_candidates([
        {**paper, "announcement_date": paper.get("announcement_date") or data.get("announcement_date")}
        for paper in data["papers"]
    ])


def validate_response(content, size, threshold):
    if not isinstance(content, str):
        raise ValueError("missing JSON response text")
    data = json.loads(content)
    if not isinstance(data, dict) or set(data) != {"papers"} or not isinstance(data["papers"], list):
        raise ValueError("expected an object with a papers array")
    results = {}
    for row in data["papers"]:
        if not isinstance(row, dict) or not {"index", "score", "reason"} <= row.keys():
            raise ValueError("missing index, score or reason")
        index, score, reason = row["index"], row["score"], row["reason"]
        if type(index) is not int or not 1 <= index <= size:
            raise ValueError(f"index outside 1..{size} or not an integer")
        if index in results:
            raise ValueError(f"duplicate index {index}")
        if type(score) is not int or not 1 <= score <= 10:
            raise ValueError(f"index {index}: score must be an integer in [1, 10]")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"index {index}: reason must be nonempty text")
        title_zh = row.get("title_zh")
        if title_zh is not None and (not isinstance(title_zh, str) or not HAN.search(title_zh)):
            raise ValueError(f"index {index}: invalid Chinese title")
        if score >= threshold and title_zh is None:
            raise ValueError(f"index {index}: recommendation requires a Chinese title")
        results[index] = {"score": score, "reason": reason.strip(),
                          "title_zh": title_zh.strip() if title_zh else None}
    missing = sorted(set(range(1, size + 1)) - results.keys())
    if missing:
        raise ValueError(f"missing indices: {missing}")
    return results


@dataclass(frozen=True)
class BudgetPlan:
    normal_requests: int
    effective_workers: int
    estimated_waves: int
    max_api_requests: int
    max_runtime_seconds: float


def calculate_budget(candidate_count, config):
    normal_requests = (candidate_count + config.batch_size - 1) // config.batch_size
    workers = min(config.max_workers, normal_requests)
    waves = (normal_requests + workers - 1) // workers if workers else 0
    theoretical_max = (2 * candidate_count - normal_requests) * (1 + config.max_retries)
    max_requests = min(theoretical_max, config.max_api_requests or (3 * normal_requests + 8))

    if config.max_runtime_seconds is not None:
        max_runtime = config.max_runtime_seconds
    elif config.strategy == "v3.0":
        max_runtime = 120 + max(90, config.request_timeout_seconds) * waves
    else:
        max_runtime = min(900, 90 + 60 * normal_requests)
    return BudgetPlan(normal_requests, workers, waves, max_requests, max_runtime)


class RequestBudget:
    """Atomically reserve a request slot and measure active SDK calls."""

    def __init__(self, max_requests, deadline, failure_threshold=None):
        self.max_requests = max_requests
        self.deadline = deadline
        self.requests_count = 0
        self.in_flight = 0
        self.peak_in_flight = 0
        self.exhausted = None
        self.stop_reason = None
        self.failure_threshold = failure_threshold
        self.consecutive_api_failures = 0
        self.peak_consecutive_api_failures = 0
        self.lock = Lock()

    def _limit(self, remaining):
        if self.stop_reason is not None:
            return self.stop_reason
        if self.requests_count >= self.max_requests:
            reason = "API request budget exhausted"
        elif remaining <= 0:
            reason = "screening time budget exhausted"
        else:
            return None
        self.exhausted = self.stop_reason = reason
        return reason

    def limit(self):
        with self.lock:
            return self._limit(self.deadline - time.monotonic())

    def reserve(self, timeout_cap, batch, attempt):
        with self.lock:
            now = time.monotonic()
            remaining = self.deadline - now
            if reason := self._limit(remaining):
                return None, reason
            self.requests_count += 1
            self.in_flight += 1
            self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
            request = {"request_id": self.requests_count, "batch": batch, "attempt": attempt,
                       "timeout": min(timeout_cap, remaining)}
            return (request, now), None

    def finish(self, *, failed, status_code=None):
        with self.lock:
            self.in_flight -= 1
            if self.failure_threshold is None:
                return
            if not failed:
                self.consecutive_api_failures = 0
                return
            self.consecutive_api_failures += 1
            self.peak_consecutive_api_failures = max(self.peak_consecutive_api_failures, self.consecutive_api_failures)
            if self.stop_reason is None:
                if type(status_code) is int and status_code in (401, 403):
                    self.stop_reason = f"API authentication or permission failure (HTTP {status_code})"
                elif self.consecutive_api_failures >= self.failure_threshold:
                    self.stop_reason = f"consecutive API failures reached {self.failure_threshold}"
            return self.stop_reason


@dataclass
class BatchResult:
    papers: list = field(default_factory=list)
    batches: list = field(default_factory=list)
    attempts: list = field(default_factory=list)
    splits: int = 0


def run_initial_batches(chunks, workers, evaluate, budget):
    if workers <= 1:
        return [evaluate(chunk, path) for path, chunk in chunks]

    results = [None] * len(chunks)
    next_position = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        running = {}
        while True:
            while next_position < len(chunks) and len(running) < workers and not budget.limit():
                path, chunk = chunks[next_position]
                running[pool.submit(evaluate, chunk, path)] = next_position
                next_position += 1
            if not running:
                break
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for task in finished:
                results[running.pop(task)] = task.result()
    # A reached budget is irreversible. The same evaluator writes clear failures
    # for unscheduled batches without starting requests.
    for position, (path, chunk) in enumerate(chunks[next_position:], next_position):
        results[position] = evaluate(chunk, path)
    return results


def filter_papers(papers, client, config=FilterConfig()):
    """Evaluate paper mappings with an OpenAI-compatible client and return a JSON-ready run."""
    started = time.monotonic()
    is_v3 = config.strategy == "v3.0"
    if is_v3:
        prompt_version = paper_filter_v3.PROMPT_VERSION
        prompt_prefix = paper_filter_v3.PROMPT_PATH.read_text(encoding="utf-8") + "\n待处理数据：\n"
    else:
        prompt_version = PROMPT_VERSION
        prompt_prefix = PROMPT.format(threshold=config.recommendation_threshold)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex
    parameters = {"model": config.model, "response_format": {"type": "json_object"},
                  "timeout": config.request_timeout_seconds}
    thinking = {}
    if config.enable_thinking != "default":
        thinking["enable_thinking"] = config.enable_thinking == "true"
    if config.thinking_budget is not None:
        thinking["thinking_budget"] = config.thinking_budget
    if thinking:
        parameters["extra_body"] = thinking
    if config.temperature is not None:
        parameters["temperature"] = config.temperature
    # A fixed-key synchronous OpenAI client reuses its thread-safe HTTP transport.
    # Prepare the wrapper once and share it without mutating client options or closing it.
    create = client.with_options(max_retries=0).chat.completions.create
    api_key = getattr(client, "api_key", None) if is_v3 else None
    attempts_per_batch = 1 + config.max_retries
    plan = calculate_budget(len(papers), config)
    deadline = started + plan.max_runtime_seconds
    failure_threshold = max(5, 2 * plan.effective_workers) if is_v3 else None
    budget = RequestBudget(plan.max_api_requests, deadline, failure_threshold)

    def evaluate(chunk, path, result):
        ids = [paper["id"] for paper in chunk]
        values = None
        failure = None
        invalid_output = False
        for attempt in range(attempts_per_batch):
            if limit := budget.limit():
                failure = limit
                break
            if not attempt:
                payload = [{"index": index, "title": paper["title"], "abstract": paper["abstract"]}
                           for index, paper in enumerate(chunk, 1)]
                prompt = prompt_prefix + json.dumps(payload, ensure_ascii=False)
            else:
                time.sleep(min(2 ** min(attempt, 4), max(0, deadline - time.monotonic())))
            reservation, limit = budget.reserve(config.request_timeout_seconds, path, attempt + 1)
            if limit:
                failure = limit
                break
            request, request_started = reservation
            request_id = request["request_id"]
            result.attempts.append(request)
            received = False
            api_status = None
            stopped_by_failure = None
            try:
                try:
                    completion = create(
                        messages=[{"role": "user", "content": prompt}],
                        **{**parameters, "timeout": request["timeout"]},
                    )
                except BaseException as exc:
                    api_status = getattr(exc, "status_code", None)
                    stopped_by_failure = budget.finish(failed=True, status_code=api_status)
                    raise
                else:
                    budget.finish(failed=False)
                finally:
                    request["elapsed_seconds"] = round(time.monotonic() - request_started, 3)
                received = True
                response_model = getattr(completion, "model", None)
                if isinstance(response_model, str) and response_model.strip():
                    request["model"] = response_model
                tokens = getattr(completion, "usage", None)
                details = getattr(tokens, "completion_tokens_details", None)
                request["usage"] = {
                    kind: value for kind, value in (
                        ("input", getattr(tokens, "prompt_tokens", None)),
                        ("output", getattr(tokens, "completion_tokens", None)),
                        ("reasoning", getattr(details, "reasoning_tokens", None)),
                    ) if type(value) is int and value >= 0
                }
                content = completion.choices[0].message.content
                if is_v3:
                    values = paper_filter_v3.validate_response(content, len(chunk))
                else:
                    values = validate_response(content, len(chunk), config.recommendation_threshold)
                request["outcome"] = "success"
                break
            except Exception as error:
                invalid_output |= received
                if is_v3 and type(api_status) is int and api_status in (401, 403):
                    reason = f"{type(error).__name__}: HTTP {api_status}"
                else:
                    reason = f"{type(error).__name__}: {error}"
                    if not received and isinstance(api_key, str) and api_key:
                        reason = reason.replace(api_key, "[redacted]")
                failure = stopped_by_failure or reason
                request["outcome"] = "invalid_response" if received else "api_error"
                request["error"] = {"batch": path, "request": request_id, "reason": reason}
                if is_v3 and type(api_status) is int:
                    request["error"]["status_code"] = api_status
                if stopped_by_failure:
                    break
                if is_v3 and isinstance(error, paper_filter_v3.ValidationError):
                    request["diagnostic"] = {"batch": path, "request": request_id, **error.diagnostic}
        if values is None and invalid_output and len(chunk) > 1:
            if limit := budget.limit():
                failure = limit
            else:
                result.splits += 1
                middle = len(chunk) // 2
                evaluate(chunk[:middle], f"{path}.1", result)
                evaluate(chunk[middle:], f"{path}.2", result)
                return

        succeeded = values is not None
        result.batches.append({"batch": path, "ids": ids, "succeeded": succeeded})
        stamp = datetime.now(timezone.utc).isoformat()
        for index, paper in enumerate(chunk, 1):
            if succeeded:
                evaluation = values[index]
            else:
                evaluation = {"reason": failure, "title_zh": None}
                if not is_v3:
                    evaluation["score"] = None
            recommended = succeeded and (
                evaluation["recommended"] if is_v3 else evaluation["score"] >= config.recommendation_threshold
            )
            result.papers.append({
                "id": paper["id"], "title": paper["title"], **evaluation,
                "model": config.model, "prompt_version": prompt_version, "screened_at": stamp,
                "announcement_date": paper.get("announcement_date"),
                "status": "success" if succeeded else "failed",
                "recommended": recommended,
            })

    def evaluate_initial(chunk, path):
        result = BatchResult()
        evaluate(chunk, path, result)
        return result

    chunks = [
        (str(number), papers[offset:offset + config.batch_size])
        for number, offset in enumerate(range(0, len(papers), config.batch_size), 1)
    ]
    workers = plan.effective_workers
    results = run_initial_batches(chunks, workers, evaluate_initial, budget)
    records = [paper for result in results for paper in result.papers]
    batches = [batch for result in results for batch in result.batches]
    attempts = sorted((request for result in results for request in result.attempts),
                      key=lambda request: request["request_id"])
    errors = [request["error"] for request in attempts if "error" in request]
    diagnostics = [request["diagnostic"] for request in attempts if "diagnostic" in request]
    response_models = Counter(request["model"] for request in attempts if "model" in request)
    request_timeouts = [request["timeout"] for request in attempts]
    usage = {
        kind: [request["usage"][kind] for request in attempts if kind in request.get("usage", {})]
        for kind in ("input", "output", "reasoning")
    }
    requests_count = len(attempts)
    retries = sum(request["attempt"] > 1 for request in attempts)
    splits = sum(result.splits for result in results)
    successful = sum(record["status"] == "success" for record in records)
    run_config = asdict(config)
    strategy_metadata = {}
    concurrency_stats = {}
    if is_v3 or config.max_workers > 1:
        concurrency_stats = {"max_workers": config.max_workers, "effective_workers": workers,
                             "peak_in_flight_requests": budget.peak_in_flight}
        strategy_metadata["requests"] = [
            {field: request[field] for field in ("request_id", "batch", "attempt", "elapsed_seconds", "outcome")}
            for request in attempts
        ]
    else:
        run_config.pop("max_workers")  # Preserve the default v2.1 archive schema.
    if is_v3:
        strategy_metadata.update(strategy=config.strategy, validation_diagnostics=diagnostics[:paper_filter_v3.MAX_DIAGNOSTICS])
        strategy_stats = {
            **paper_filter_v3.score_stats(records),
            "budget_mode": "auto" if config.max_runtime_seconds is None else "explicit",
            "normal_requests": plan.normal_requests,
            "estimated_waves": plan.estimated_waves,
            "stop_reason": budget.stop_reason,
            "failure_threshold": failure_threshold,
            "peak_consecutive_api_failures": budget.peak_consecutive_api_failures,
        }
    else:
        run_config.pop("strategy")  # Preserve the existing v2.1 archive format.
        scores = Counter(record["score"] for record in records if record["status"] == "success")
        strategy_stats = {"score_distribution": {str(score): scores[score] for score in range(1, 11)}}
    return {
        "run_id": run_id, "prompt_version": prompt_version, "config": run_config, **strategy_metadata,
        "api_parameters": {**parameters, "sdk_max_retries": 0}, "batches": batches,
        "inputs": [
            {"id": paper["id"], "title_sha256": sha256(paper["title"].encode("utf-8")).hexdigest(),
             "abstract_sha256": sha256(paper["abstract"].encode("utf-8")).hexdigest()}
            for paper in papers
        ],
        "papers": records, "request_errors": errors, "response_models": dict(response_models),
        "stats": {
            "candidates": len(papers), "successful": successful, "failed": len(papers) - successful,
            "recommended": sum(paper["recommended"] for paper in records), **strategy_stats, **concurrency_stats,
            "api_requests": requests_count, "max_api_requests": plan.max_api_requests,
            "max_runtime_seconds": plan.max_runtime_seconds, "budget_exhausted": budget.exhausted, "retries": retries,
            "request_timeout_seconds": {
                "min": min(request_timeouts, default=None), "max": max(request_timeouts, default=None),
            },
            "batch_splits": splits, "elapsed_seconds": round(time.monotonic() - started, 3),
            "tokens": {kind: {"total": sum(values) if requests_count and len(values) == requests_count else None,
                              "reported_total": sum(values) if values else None,
                              "reported_requests": len(values)}
                       for kind, values in usage.items()},
        },
    }


def save_run(path, run):
    """Publish complete JSON atomically and refuse to overwrite an existing run."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(run, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.close()
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main(argv=None, *, runtime_limit_seconds=None):
    from openai import OpenAI

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    defaults = FilterConfig()
    parser.add_argument("--strategy", choices=STRATEGIES, default=defaults.strategy)
    parser.add_argument("--model", default=defaults.model)
    parser.add_argument("--batch-size", type=int, default=defaults.batch_size)
    parser.add_argument("--temperature", type=float, help="Only set for models that support temperature")
    parser.add_argument("--recommendation-threshold", type=int, default=defaults.recommendation_threshold)
    parser.add_argument("--max-workers", type=int, choices=range(1, 11), default=defaults.max_workers)
    parser.add_argument("--max-retries", type=int, default=defaults.max_retries)
    parser.add_argument("--max-api-requests", type=int)
    parser.add_argument("--max-runtime-seconds", type=float)
    parser.add_argument("--enable-thinking", choices=THINKING_MODES, default=defaults.enable_thinking)
    parser.add_argument("--thinking-budget", type=int)
    parser.add_argument("--request-timeout-seconds", type=float, default=defaults.request_timeout_seconds)
    parser.add_argument("--limit", type=int, help="Use the first N candidates in production order")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.output.resolve() == (ARCHIVE / "delivery.json").resolve():
        parser.error("--output cannot be the production delivery state")
    if args.output.exists():
        parser.error("--output already exists; choose a new file")
    try:
        config = FilterConfig(
            model=args.model, batch_size=args.batch_size, temperature=args.temperature,
            recommendation_threshold=args.recommendation_threshold, max_retries=args.max_retries,
            max_api_requests=args.max_api_requests, max_runtime_seconds=args.max_runtime_seconds,
            enable_thinking=args.enable_thinking, thinking_budget=args.thinking_budget,
            request_timeout_seconds=args.request_timeout_seconds, strategy=args.strategy, max_workers=args.max_workers,
        )
        papers = load_candidates(args.input)[:args.limit]
        if runtime_limit_seconds is not None:
            runtime = calculate_budget(len(papers), config).max_runtime_seconds
            if runtime > runtime_limit_seconds:
                raise ValueError(
                    f"Computed runtime budget ({runtime:g}s) exceeds the Actions limit "
                    f"({runtime_limit_seconds:g}s). Increase --max-workers or set a shorter "
                    "--max-runtime-seconds before running this experiment."
                )
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    client = OpenAI(api_key=os.getenv("DASHSCOPE_API_KEY"),
                    base_url="https://dashscope.aliyuncs.com/compatible-mode/v1")
    run = filter_papers(papers, client, config)
    run["experiment"] = {"input_path": str(args.input), "output_path": str(args.output), "limit": args.limit}
    save_run(args.output, run)
    stats = run["stats"]
    print(f"{run['run_id']}: {stats['successful']}/{stats['candidates']} scored; saved to {args.output}")
    return int(bool(stats["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
