from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from openai import APIStatusError

from paper_document import document_bytes, to_markdown
from paper_fulltext_parse_experiment import PARSE_L3, PARSE_SAMPLE
from paper_l2_analysis import run_l2, prepare_l2
from paper_l2_dashscope import MODELS, RunBudget, DashScopeL2Backend, load_profiles
from paper_fulltext_fetch import BASE, acquire
from paper_l2_model_experiment import (DEFAULT_PROFILE, MAX_OUTPUT_TOKENS, REPORT_NAMES, compare, folded, load_options,
                                      observed_validation, preflight, prepare,
                                      safe_to_publish, selected_papers)
from paper_signal_history import sha
from test_paper_l2_analysis import plan, sample_output, synthetic_document, target
from test_paper_fulltext_fetch import Clock, POLICY, Response, Session

REPO = Path(__file__).resolve().parents[1]
BASIS = "https://help.aliyun.com/zh/model-studio/models"
PRIVATE_PHRASE = "A private synthetic paragraph that should never appear in the comparison outputs. " * 4


def profile_settings(**changes):
    model = {"context_tokens": 400000, "max_input_tokens": 350000, "max_output_tokens": 8192,
             "thinking": "off", "json_mode": True, "output_cap_includes_reasoning": True,
             "capability_source": BASIS, "pricing_source": BASIS,
             "pricing_tiers": [{"max_input_tokens": 350000, "input": "2", "output": "6", "cached_input": "0.5"}],
             **changes}
    return {"region": "cn-beijing", "currency": "CNY", "verified_on": "2026-12-10",
            "models": {name: deepcopy(model) for name in MODELS}}


def provider_error(status, code="Overloaded"):
    response = SimpleNamespace(status_code=status, headers={"retry-after": "2"}, request=SimpleNamespace(headers={}),
                               history=[], next_request=None)
    return APIStatusError("Sensitive provider details", response=response, body={"code": code})


def successful(model, output, *, usage=None, finish="stop"):
    return {"model": model, "choices": [{"finish_reason": finish,
            "message": {"content": output, "reasoning_content": "PRIVATE REASONING NEVER PUBLISHED"}}], "usage": usage}


class Client:
    def __init__(self, callback, catalog=MODELS):
        self.callback = callback
        self.requests = []
        self.catalog_calls = 0
        self.catalog = catalog
        self.models = SimpleNamespace(list=self.list_models)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def list_models(self):
        self.catalog_calls += 1
        return SimpleNamespace(data=[SimpleNamespace(id=name) for name in self.catalog])

    def create(self, **params):
        self.requests.append(params)
        return self.callback(**params)

    def __enter__(self):
        return self

    def __exit__(self, *errors):
        return False


class DashScopeAdapterTests(TestCase):
    def setUp(self):
        row = target("2612.10944")
        self.request = prepare_l2(synthetic_document(row), row)
        self.answer = json.dumps(sample_output(self.request))

    def test_unknown_usage_stays_unknown_and_keeps_reservation(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings())[2][name]
        client = Client(lambda **_: successful(name, self.answer))
        ledger = RunBudget(max_requests=1, max_output_tokens=2000, limit_cny=Decimal("10"))
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        result = run_l2(self.request, backend)
        self.assertEqual(result.status, "validated")
        self.assertEqual(set(backend.attempts[0]["usage"].values()), {None})
        self.assertIsNone(backend.attempts[0]["cost_cny"])
        self.assertEqual(ledger.output_charged, 2000)
        self.assertGreater(ledger.charged, 0)
        payload = client.requests[0]
        self.assertEqual(payload["extra_body"], {"enable_search": False, "enable_thinking": False})
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["max_completion_tokens"], 2000)
        self.assertNotIn("max_tokens", payload)
        self.assertNotIn("PRIVATE REASONING", str(result.to_dict()))

    def test_retry_pool_is_bounded_and_bad_json_is_not_retried(self):
        name = MODELS[1]
        profile = load_profiles(profile_settings())[2][name]
        replies = iter([provider_error(503), successful(name, "{"), provider_error(503)])

        def complete(**_):
            response = next(replies)
            if isinstance(response, Exception):
                raise response
            return response

        client = Client(complete)
        ledger = RunBudget(max_requests=4, max_output_tokens=10000, limit_cny=Decimal(6), max_retry_requests=1)
        sleep = []
        backend = DashScopeL2Backend(client, profile, ledger, 2000, sleep=sleep.append)
        result = run_l2(self.request, backend)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.reason, "Invalid L2 model JSON")
        self.assertEqual([item["http_status"] for item in backend.attempts], [503, 200])
        self.assertEqual(ledger.retry_requests, 1)
        self.assertEqual(sleep, [2])
        next_call = DashScopeL2Backend(client, profile, ledger, 2000, sleep=sleep.append)
        run_l2(self.request, next_call)
        self.assertEqual(len(next_call.attempts), 1)
        self.assertEqual(len(client.requests), 3)

    def test_usage_and_cached_fee_and_model_mismatch(self):
        name = MODELS[2]
        profile = load_profiles(profile_settings())[2][name]
        usage = {"prompt_tokens": 1000, "completion_tokens": 100,
                 "prompt_tokens_details": {"cached_tokens": 800},
                 "completion_tokens_details": {"reasoning_tokens": 30}}
        client = Client(lambda **_: successful(name, self.answer, usage=usage))
        ledger = RunBudget(max_requests=2, max_output_tokens=4000, limit_cny=Decimal("10"))
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "validated")
        self.assertEqual(backend.attempts[0]["usage"]["reasoning_tokens"], 30)
        self.assertEqual(Decimal(backend.attempts[0]["cost_cny"]), Decimal("0.0014"))
        self.assertEqual(ledger.output_charged, 100)
        mismatch = Client(lambda **_: successful("another-model", self.answer))
        backend = DashScopeL2Backend(mismatch, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(ledger.stop_reason, "unexpected_returned_model")

    def test_stream_reads_only_final_answer_and_usage(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings(thinking="on", stream=True))[2][name]
        events = [{"model": name, "choices": [{"index": 0, "delta": {"reasoning_content": "PRIVATE SECRET THOUGHT"}}]},
                  {"model": name, "choices": [{"index": 0, "delta": {"content": self.answer[:50]}}]},
                  {"model": name, "choices": [{"index": 0, "delta": {"content": self.answer[50:]}, "finish_reason": "stop"}]},
                  {"model": name, "choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 20}}]

        class Stream:
            def __enter__(self):
                return iter(events)

            def __exit__(self, *errors):
                return False

        client = Client(lambda **_: Stream())
        ledger = RunBudget(max_requests=1, max_output_tokens=2000, limit_cny=Decimal("10"))
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        result = run_l2(self.request, backend)
        self.assertEqual(result.status, "validated")
        self.assertTrue(backend.attempts[0]["reasoning_observed"])
        self.assertTrue(client.requests[0]["stream_options"]["include_usage"])
        self.assertNotIn("PRIVATE SECRET THOUGHT", str(backend.attempts) + str(result.to_dict()))

    def test_preflight_refuses_unknown_pricing_and_excess_input_or_cost(self):
        profile = profile_settings()
        profile["models"][MODELS[0]]["pricing_tiers"] = []
        with self.assertRaisesRegex(ValueError, "tariff"):
            load_profiles(profile)
        profiles = load_profiles(profile_settings())[2]
        entries = [(None, self.request, "")]
        self.assertEqual(preflight(entries, profiles, 2000, 2, Decimal(".01"))["status"], "cost_preflight_refused")
        small = load_profiles(profile_settings(max_input_tokens=5000))[2]
        with self.assertRaisesRegex(ValueError, "context_prescreen"):
            preflight(entries, small, 2000, 2, Decimal(10))

    def test_default_profile_prices_and_smoke_with_observed_document_sizes(self):
        args = SimpleNamespace(max_cost_cny="30", max_output_tokens=32_768, run_id="smoke")
        with patch.dict("os.environ", {"L2_DASHSCOPE_PROFILE": ""}):
            region, _, profiles = load_options(args)
            with self.assertRaisesRegex(ValueError, r"\[1, 32768\]"):
                load_options(SimpleNamespace(max_cost_cny="30", max_output_tokens=32_769, run_id="smoke"))
        self.assertEqual(region, "cn-beijing")
        self.assertIsNone(profiles[MODELS[0]].context_tokens)
        self.assertEqual(profiles[MODELS[0]].cost(1_000_000, 1_000_000), Decimal("3.5"))
        self.assertEqual(profiles[MODELS[1]].cost(256000, 1000), Decimal("0.520"))
        self.assertEqual(profiles[MODELS[1]].cost(256001, 1000), Decimal("1.560006"))
        self.assertEqual(profiles[MODELS[2]].cost(1_000_000, 1_000_000), Decimal(40))
        entries = [(None, replace(self.request, user_message=self.request.user_message + "x" * size), "")
                   for size in (187246, 82200)]
        estimate = preflight(entries, profiles, args.max_output_tokens, 2, Decimal(30))
        self.assertEqual(estimate["status"], "ready")
        self.assertFalse(estimate["strict_cost_upper_bound"])
        self.assertEqual(estimate["input_projection_counts"], {"payload_bytes_with_margin": 6})

    def test_verified_lower_model_limit_still_rejects_request_before_inference(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings(max_output_tokens=16_384))[2][name]
        client = Client(lambda **_: self.fail("model request above the configured cap"))
        ledger = RunBudget(max_requests=1, max_output_tokens=MAX_OUTPUT_TOKENS, limit_cny=Decimal(30))
        backend = DashScopeL2Backend(client, profile, ledger, MAX_OUTPUT_TOKENS)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(backend.failure, "output_limit_exceeds_documented_model_cap")
        self.assertEqual(ledger.requests, 0)

    def test_known_tokens_are_preferred_only_for_the_exact_request_fingerprint(self):
        settings = json.loads(DEFAULT_PROFILE.read_bytes())
        name = MODELS[0]
        original = load_profiles(settings)[2][name].request_estimate(self.request.messages(), 2000)
        settings["models"][name]["known_input_tokens"] = {original.request_sha256: 4321}
        profile = load_profiles(settings)[2][name]
        known = profile.request_estimate(self.request.messages(), 2000)
        self.assertEqual((known.input_tokens, known.input_basis), (4321, "recorded_provider_usage"))
        self.assertEqual(known.cost_cny, profile.cost(4321, 2000))
        self.assertEqual(profile.request_estimate(self.request.messages(), 2001).input_basis, "payload_bytes_with_margin")
        # Retry reserves are informational during preflight.
        profiles = load_profiles(settings)[2]
        estimate = preflight([(None, self.request, "")], profiles, 2000, 2, Decimal(30))
        primary = Decimal(estimate["primary_cost_estimate_cny"])
        revised = preflight([(None, self.request, "")], profiles, 2000, 2, primary)
        self.assertEqual(revised["status"], "ready")
        self.assertGreater(Decimal(revised["cost_estimate_with_retry_pool_cny"]), primary)

    def test_above_projection_uses_real_usage_then_stops_only_at_budget(self):
        name = MODELS[2]
        settings = json.loads(DEFAULT_PROFILE.read_bytes())
        settings["models"][name]["stream"] = False
        profile = load_profiles(settings)[2][name]
        estimate = profile.request_estimate(self.request.messages(), 2000)
        usage = {"prompt_tokens": estimate.input_tokens * 2, "completion_tokens": 100}
        real_cost = profile.cost(usage["prompt_tokens"], usage["completion_tokens"])
        self.assertGreater(real_cost, estimate.cost_cny)
        limit = real_cost + estimate.cost_cny + Decimal("0.000001")
        ledger = RunBudget(max_requests=3, max_output_tokens=6000, limit_cny=limit)
        client = Client(lambda **_: successful(name, self.answer, usage=usage))
        for step in range(2):
            backend = DashScopeL2Backend(client, profile, ledger, 2000)
            self.assertEqual(run_l2(self.request, backend).status, "validated")
            self.assertEqual(ledger.charged, real_cost * (step + 1))
            self.assertEqual(ledger.stop_reason, "cost_budget_exhausted" if step else None)
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(len(client.requests), 2)

    def test_observed_evidence_counts_invalid_block_even_when_json_schema_passes(self):
        analysis = sample_output(self.request)
        analysis["analysis"]["experiments"]["key_results"][0]["block_ids"] = ["b999999"]
        metrics = observed_validation(json.dumps(analysis), self.request.block_ids)
        self.assertTrue(metrics["schema_valid"])
        self.assertEqual(metrics["citation_total"] - metrics["citation_valid"], 1)
        self.assertFalse(observed_validation("{", self.request.block_ids)["schema_valid"])
        self.assertIsNone(observed_validation(None, self.request.block_ids)["schema_valid"])

    def test_truncated_final_answer_never_retries_or_becomes_an_l2_result(self):
        name = MODELS[0]
        profile = load_profiles(profile_settings())[2][name]
        client = Client(lambda **_: successful(name, self.answer, finish="length"))
        ledger = RunBudget(max_requests=3, max_output_tokens=6000, limit_cny=Decimal(10), max_retry_requests=2)
        backend = DashScopeL2Backend(client, profile, ledger, 2000)
        self.assertEqual(run_l2(self.request, backend).status, "failed")
        self.assertEqual(backend.failure, "incomplete_or_non_text_final_answer")
        self.assertEqual(backend.attempts[0]["finish_reason"], "length")
        self.assertEqual(len(client.requests), 1)

    def test_publication_guard_detects_folded_long_verbatim_passage(self):
        self.assertFalse(safe_to_publish({"text": "Prefix " + PRIVATE_PHRASE.upper()}, folded(PRIVATE_PHRASE)))
        self.assertTrue(safe_to_publish({"text": "概述。"}, folded(PRIVATE_PHRASE)))


def create_prepared(root, mode):
    rows = [target(identifier[:-2], position=index) for index, (identifier, _) in enumerate(PARSE_SAMPLE)]
    fixed = plan(rows, [row for row in rows if row["id"] + "v1" in PARSE_L3])
    fixed.update(code_sha="b" * 40, provenance={"archive_ref": "a" * 40})
    cache = root / "cache"
    cache.mkdir(mode=0o700)
    output_rows, by_id = [], {}
    for row in selected_papers(fixed, mode):
        document = synthetic_document(row)
        document["blocks"][0]["content"] += PRIVATE_PHRASE
        folder = cache / "parse-comparison" / f"{row['id']}v{row['version']}"
        folder.mkdir(parents=True, mode=0o700)
        data = document_bytes(document)
        markdown = to_markdown(document)
        (folder / "paper_document.json").write_bytes(data)
        (folder / "paper.md").write_text(markdown)
        request = prepare_l2(document, row, markdown=markdown)
        by_id[row["id"]] = request
        output_rows.append({"id": row["id"], "version": row["version"], "status": "parsed",
                            "source_sha256": document["source_sha256"], "paper_document_sha256": sha(data),
                            "markdown_sha256": sha(markdown.encode())})
    (cache / "prepared.json").write_text(json.dumps({"mode": mode, "run_id": "comparison", "plan": fixed,
                                                   "parsed": {"papers": output_rows}, "arxiv_budget": {}}))
    return SimpleNamespace(mode=mode, run_id="comparison", output_dir=root / "reports", cache_dir=cache,
                           max_output_tokens=3000, max_cost_cny=Decimal(30)), by_id


class ComparisonTests(TestCase):
    def test_prepare_smoke_uses_existing_fetch_and_parser_for_only_two_papers(self):
        rows = [target(identifier[:-2], position=index) for index, (identifier, _) in enumerate(PARSE_SAMPLE)]
        fixed = plan(rows, [row for row in rows if row["id"] + "v1" in PARSE_L3])
        provenance = {"archive_files": {}}
        fixed.update(code_sha="b" * 40, provenance=provenance)
        sample = selected_papers(fixed, "smoke")
        clock = Clock()
        body = (b'<article class="ltx_document"><h1>Synthetic paper</h1>'
                b'<section><h2>Method</h2><p>Synthetic experimental details.</p></section></article>')
        session = Session(clock, [Response(POLICY, mime="text/plain"), *[
            Response(body, headers={"Link": f"<{BASE}/abs/{row['id']}>; rel=canonical"}) for row in sample
        ]])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            args = SimpleNamespace(cache_dir=root / "cache", mode="smoke", run_id="smoke-prepare",
                                   archive_dir=root / "archive")

            def mock_acquire(targets, **kwargs):
                return acquire(targets, **kwargs, clock=clock, sleep=clock.sleep,
                               gate_path=root / "gate", session_factory=lambda: session)

            with (patch("paper_l2_model_experiment.prepare_fixed_plan", return_value=(fixed, {}, provenance)),
                  patch("paper_l2_model_experiment.attach_pinned_abstracts", side_effect=lambda targets, *_: targets),
                  patch("paper_l2_model_experiment.acquire", side_effect=mock_acquire)):
                prepare(args)
            parsed = json.loads((args.cache_dir / "prepared.json").read_bytes())["parsed"]
            self.assertEqual(parsed["parsed"], 2)
            self.assertEqual([row["id"] for row in parsed["papers"]], [row["id"] for row in sample])
            self.assertEqual(len(session.calls), 3)

    def test_smoke_and_full_share_exact_input_and_only_export_allowed_files(self):
        profiles = load_profiles(profile_settings(max_output_tokens=32_768, thinking="default"))
        for mode, papers, output_budget in (("smoke", 2, 262_144), ("full", 10, 1_081_344)):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                root = Path(directory)
                args, prepared = create_prepared(root, mode)
                args.max_output_tokens = MAX_OUTPUT_TOKENS

                def complete(**params):
                    request = prepared[json.loads(params["messages"][1]["content"])["paper"]["id"]]
                    answer = sample_output(request)
                    answer["overview"]["recommendation"]["text"] = f"建议复查。{params['model']}"
                    return successful(params["model"], json.dumps(answer))

                client = Client(complete)
                with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "never-expose-this-key"}):
                    report = compare(args, profiles, client_factory=lambda *_: client)
                self.assertEqual(report["published_analyses"], papers * 3)
                self.assertEqual(len(client.requests), papers * 3)
                self.assertEqual(client.catalog_calls, 1)
                self.assertEqual(report["config"]["max_run_output_tokens"], output_budget)
                self.assertEqual(report["config"]["max_cost_cny"], "30")
                for request in client.requests:
                    self.assertEqual(request["max_completion_tokens"], 32_768)
                    self.assertNotIn("enable_thinking", request["extra_body"])
                for start in range(0, len(client.requests), 3):
                    trio = client.requests[start:start + 3]
                    self.assertEqual([item["model"] for item in trio], list(MODELS))
                    self.assertTrue(all(item["messages"] == trio[0]["messages"] for item in trio))
                output = args.output_dir
                self.assertEqual({path.name for path in output.iterdir()}, {*REPORT_NAMES, "review.md", "model_mapping.json"})
                for artifact in output.iterdir():
                    contents = artifact.read_text()
                    self.assertNotIn(PRIVATE_PHRASE.strip(), contents)
                    self.assertNotIn("PRIVATE REASONING", contents)
                    self.assertNotIn("never-expose-this-key", contents)
                review = (output / "review.md").read_text()
                self.assertTrue(all(name not in review for name in MODELS))
                self.assertEqual(len(json.loads((output / "l3_selection_comparison.json").read_bytes())), 3)
                self.assertFalse((args.cache_dir / "acquisition_state.json").exists())

    def test_account_catalog_and_preflight_fail_closed_before_inference(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, _ = create_prepared(Path(directory), "smoke")
            args.max_cost_cny = Decimal("0.001")
            no_inference = Client(lambda **_: self.fail("paid call"), catalog=MODELS[:-1])
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: no_inference)
                self.assertEqual(report["preflight"]["status"], "cost_preflight_refused")
                self.assertEqual(no_inference.catalog_calls, 0)
                args.max_cost_cny = Decimal(30)
                args.output_dir = args.output_dir.with_name("again")
                report = compare(args, profiles, client_factory=lambda *_: no_inference)
                self.assertEqual(report["preflight"]["status"], "required_exact_model_not_in_region_catalog")
                self.assertEqual(no_inference.catalog_calls, 1)
                self.assertFalse(no_inference.requests)

    def test_three_models_report_raw_validation_and_kind_repairs_separately(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, prepared = create_prepared(Path(directory), "smoke")

            def complete(**params):
                paper_id = json.loads(params["messages"][1]["content"])["paper"]["id"]
                answer = sample_output(prepared[paper_id])
                if paper_id == "2612.11656":
                    answer["analysis"]["evidence_and_limitations"]["demonstrated"]["items"][0]["kind"] = "Fact"
                elif params["model"] == MODELS[0]:
                    answer["overview"]["contribution"].update(kind="Analysis", block_ids=["b999999"])
                elif params["model"] == MODELS[1]:
                    answer["overview"]["contribution"]["kind"] = PRIVATE_PHRASE
                return successful(params["model"], json.dumps(answer))

            client = Client(complete)
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: client)
            self.assertEqual(report["published_analyses"], 5)
            self.assertEqual(len(client.requests), 6)
            results = json.loads((args.output_dir / "l2_results.json").read_bytes())
            metrics = json.loads((args.output_dir / "model_metrics.json").read_bytes())
            for row in results[:3]:
                self.assertFalse(row["first_output"]["schema_valid"])
                self.assertTrue(row["first_output"]["full_validation_passed"])
                self.assertEqual(row["kind_normalization_count"], 1)
                self.assertEqual(row["kind_normalizations"][0]["after"], "Analysis")
            invalid, withheld_audit, valid = results[3:]
            self.assertEqual(invalid["status"], "failed")
            self.assertEqual(invalid["kind_normalization_count"], 1)
            self.assertEqual(metrics[invalid["alias"]]["first_schema_pass_rate"], 0.0)
            self.assertEqual(metrics[invalid["alias"]]["post_normalization_full_validation_pass_rate"], 0.5)
            self.assertEqual(metrics[invalid["alias"]]["kind_normalization_count"], 2)
            self.assertEqual(withheld_audit["status"], "validated")
            self.assertIsNone(withheld_audit["kind_normalizations"][0]["before"])
            self.assertTrue(withheld_audit["kind_normalizations"][0]["before_withheld"])
            self.assertNotIn(PRIVATE_PHRASE.strip(), str(results))
            self.assertEqual(metrics[valid["alias"]]["first_schema_pass_rate"], 0.5)
            self.assertEqual(metrics[valid["alias"]]["post_normalization_full_validation_pass_rate"], 1.0)

    def test_missing_fixed_parse_never_sends_a_partial_cohort(self):
        profiles = load_profiles(profile_settings())
        with TemporaryDirectory() as directory:
            args, _ = create_prepared(Path(directory), "smoke")
            prepared = args.cache_dir / "prepared.json"
            data = json.loads(prepared.read_bytes())
            data["parsed"]["papers"][1]["status"] = "failed"
            prepared.write_text(json.dumps(data))
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock-only"}):
                report = compare(args, profiles, client_factory=lambda *_: self.fail("model client created"))
            self.assertEqual(report["preflight"]["status"], "fixed_cohort_incomplete")
            self.assertEqual(report["paid_requests_attempted"], 0)

    def test_workflow_is_manual_and_only_uploads_allowlisted_files(self):
        workflow = (REPO / ".github/workflows/l2-model-comparison-experiment.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("default: 32768", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertIn("group: paper-fulltext-acquisition-experiment", workflow)
        self.assertIn("DASHSCOPE_API_KEY: ${{ secrets.DASHSCOPE_API_KEY }}", workflow)
        paths = [line.strip().split("/")[-1] for line in workflow.splitlines() if "/reports/" in line]
        self.assertEqual(set(paths), {*REPORT_NAMES, "review.md", "model_mapping.json"})
