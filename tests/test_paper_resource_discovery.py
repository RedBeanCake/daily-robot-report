import base64
import json
from pathlib import Path
import socket
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from paper_filter import load_candidates
from paper_signal_sources import github, project_page, radar
from paper_signal_sources.http_utils import HttpBudget, SourceError
from paper_signal_sources.resources import make_link, text_links
from paper_signals import Config, collect_signals, digest, load_archive, summary
from test_paper_signals import P1, P2, P3, Reply, Transport, atom, paper, repo, rpc

BASE = "https://robot.example/"


class WebReply:
    def __init__(self, content=b"", status=200, headers=None):
        self.content = content
        self.status = status
        self.headers = headers if headers is not None else {"Content-Type": "text/html"}

    def getheader(self, key):
        return self.headers.get(key)

    def read1(self, size):
        data, self.content = self.content[:size], self.content[size:]
        return data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class WebConnection:
    sock = None

    def __init__(self, host, address, timeout, router, calls):
        self.host = host
        self.address = address
        self.timeout = timeout
        self.router = router
        self.calls = calls

    def request(self, method, path, headers):
        self.calls.append((self.host, self.address, self.timeout, method, path, headers))
        self.path = path

    def getresponse(self):
        return self.router(self.host, self.path)

    def close(self):
        pass


def resolve(addresses):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]


def fake_project(router, *, budget=None, resolver=None):
    calls = []
    budget = budget or HttpBudget(20, 30, 15)
    client = project_page.ProjectClient(
        budget, resolver=resolver or (lambda *_args, **_kw: resolve(["93.184.216.34"])),
        connection_factory=lambda host, address, timeout: WebConnection(host, address, timeout, router, calls),
    )
    return budget, client, calls


class ProjectTests(TestCase):
    def test_extract_multiple_anchor_resources_no_script_or_subpage_requests(self):
        html = b'''<html><title>Robot title</title><meta name="citation_arxiv_id" content="2612.10001">
          <h1>Robot project</h1>
          <script>location.href = 'https://internal.invalid';</script>
          <a href="https://github.com/robot/code" aria-label="Code">launch</a>
          <a href="https://github.com/robot/second" title="Implementation">another</a>
          <a href="https://huggingface.co/robot/model">Weights</a>
          <a href="https://huggingface.co/datasets/robot/data">Data</a>
          <a href="./downloads/checkpoint.ckpt">Model</a>
          <a href="./docs/code">Repository</a>
          <a href="#coming">Code</a>
          <a href="https://github.com/robot/upcoming">Code coming soon</a>
          <a href="https://github.com/nerfies/nerfies.github.io">Project page template</a>
          <a href="https://github.com/unlisted/template" aria-label="Website template">source</a>
          <a href="https://example.org/ordinary">reference</a>
        </html>'''
        budget, client, calls = fake_project(lambda *_: WebReply(html))
        records, stats = project_page.collect(
            [paper()], {P1: [make_link(BASE + "site/", "arxiv_comment", "now", "project")]}, client, 5,
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(budget.total, 1)
        resources = records[P1]["links"]
        self.assertEqual([r["type"] for r in resources], [
            "github_repository", "github_repository", "model", "dataset", "model", "code",
        ])
        evidence = resources[0]["evidence"][0]
        self.assertEqual((evidence["anchor_text"], evidence["link_role_hint"], evidence["paper_match"]),
                         ("launch", "code", "citation_arxiv_id"))
        self.assertEqual(evidence["association_evidence_level"], "strong")
        self.assertEqual(resources[-1]["url"], BASE + "site/docs/code")
        self.assertEqual(resources[-1]["evidence"][0]["original_href"], "./docs/code")
        self.assertEqual(stats["coverage_gain"], {"github_repository": 1, "model": 1, "dataset": 1})
        self.assertEqual(stats["new_unique_github_candidates"], 2)

    def test_dedup_page_with_trailing_slash_and_preserve_paper_specific_evidence(self):
        html = (f'<meta name="citation_arxiv_id" content="{P1}">'
                '<a href="https://github.com/robot/code">Official Code</a>').encode()
        _, client, calls = fake_project(lambda *_: WebReply(html))
        sources = {
            P1: [make_link(BASE + "project/", "arxiv_comment", "now", "project")],
            P2: [make_link(BASE + "project", "huggingface", "now", "project")],
        }
        records, stats = project_page.collect([paper(), paper(P2)], sources, client, 5)
        self.assertEqual(stats["unique_pages"], 1)
        self.assertEqual(stats["http_visited_pages"], 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(records[P1]["links"][0]["evidence"][0]["paper_match"], "citation_arxiv_id")
        self.assertEqual(records[P2]["links"][0]["evidence"][0]["paper_match"], "conflicting_arxiv_id")

    def test_only_explicit_or_paper_linked_pages_are_candidates(self):
        for url, expected in (
            ("https://example.org/plain", None), ("https://doe.github.io/", None),
            ("https://doe.github.io/my-method/", "paper_linked_github_pages_project_path"),
            ("https://nerfies.github.io/nerfies.github.io", None),
        ):
            self.assertEqual(project_page.candidate_reason(make_link(url, "arxiv_abstract", "now")), expected)
        for url in ("https://doi.org/10/example", BASE + "test.pdf", "https://huggingface.co/test/model"):
            with self.assertRaisesRegex(SourceError, "unsupported_target"):
                project_page.target(url)

    def test_no_proxy_credentials_and_pinned_redirects_are_checked_again(self):
        dns_calls = []

        def resolver(host, *_args, **_kw):
            dns_calls.append(host)
            return resolve(["93.184.216.34"] if len(dns_calls) == 1 else ["127.0.0.1"])

        budget, client, calls = fake_project(
            lambda *_: WebReply(status=302, headers={"Location": "https://redirect.example/"}),
            resolver=resolver,
        )
        with patch.dict("os.environ", {"HTTPS_PROXY": "http://proxy", "GITHUB_TOKEN": "secret", "ALPHAXIV_API_KEY": "secret"}):
            with self.assertRaisesRegex(SourceError, "unsafe_target"):
                client.fetch(BASE)
        self.assertEqual(dns_calls, ["robot.example", "redirect.example"])
        self.assertEqual((len(calls), budget.total), (1, 1))
        self.assertEqual(calls[0][1], "93.184.216.34")
        self.assertNotIn("Authorization", calls[0][-1])
        self.assertNotIn("Cookie", calls[0][-1])

        def public_redirect(host, _):
            return (WebReply(status=302, headers={"Location": "https://redirect.example/site"}) if host == "robot.example"
                    else WebReply(b"<a href='/code'>Code</a>"))

        budget, client, calls = fake_project(public_redirect)
        self.assertEqual(client.fetch(BASE).final_url, "https://redirect.example/site")
        self.assertEqual((len(calls), budget.total), (2, 2))

    def test_private_mixed_dns_userinfo_and_rebinding_peer(self):
        for url in ("http://robot.example/", "https://user:pass@robot.example/", "https://localhost/",
                    "https://127.0.0.1/", "https://169.254.169.254/", "https://2130706433/",
                    "https://[::1]/", "https://[64:ff9b::a00:1]/", "https://robot.example:8080/"):
            with self.subTest(url=url), self.assertRaisesRegex(SourceError, "unsafe_target"):
                project_page.target(url)
        budget, client, calls = fake_project(lambda *_: self.fail("must not connect"),
                                            resolver=lambda *_a, **_kw: resolve(["93.184.216.34", "10.0.0.1"]))
        with self.assertRaisesRegex(SourceError, "unsafe_target"):
            client.fetch(BASE)
        self.assertEqual((len(calls), budget.total), (0, 0))

        raw = Mock()
        raw.getpeername.return_value = ("10.10.10.10", 443)
        with patch("paper_signal_sources.project_page.socket.socket", return_value=raw):
            connection = project_page.PinnedHTTPSConnection("robot.example", "93.184.216.34", 4)
            with self.assertRaisesRegex(SourceError, "unsafe_peer"):
                connection.connect()
        raw.connect.assert_called_once_with(("93.184.216.34", 443))
        raw.close.assert_called_once()
        raw.getpeername.return_value = ("93.184.216.34", 443)
        with patch("paper_signal_sources.project_page.socket.socket", return_value=raw), patch.object(
            connection._context, "wrap_socket",
        ) as wrap:
            connection.connect()
        wrap.assert_called_once_with(raw, server_hostname="robot.example")

    def test_time_size_and_invalid_content_are_isolated_from_other_pages(self):
        def router(host, path):
            if path == "/large":
                return WebReply(b"x" * (project_page.BODY_CAP + 5))
            if path == "/timeout":
                raise socket.timeout("private network failure")
            if path == "/video":
                return WebReply(b"data", headers={"Content-Type": "video/mp4"})
            if path == "/missing":
                return WebReply(status=404)
            return WebReply(b"<script>document.write('content')</script>")

        budget, client, _ = fake_project(router)
        links = [make_link(BASE + path, "arxiv_abstract", "now", "project")
                 for path in ("large", "timeout", "video", "missing", "dynamic")]
        records, stats = project_page.collect([paper()], {P1: links}, client, 3)
        self.assertEqual([p["status"] for p in records[P1]["pages"]],
                         ["response_too_large", "timeout", "unsupported_content_type", "http_error", "possible_dynamic"])
        self.assertEqual(stats["parsed_pages"], 1)
        self.assertEqual(stats["inaccessible_pages"], 4)
        self.assertEqual(budget.total, 5)

    def test_budget_and_priority_preserve_partial_results(self):
        budget, client, calls = fake_project(
            lambda *_: WebReply(b'<a href="https://github.com/robot/new">Code</a>'),
            budget=HttpBudget(10, 30, 15),
        )
        links = {
            P1: [make_link(BASE + "first", "arxiv_abstract", "now", "project"),
                 make_link("https://github.com/robot/existing", "arxiv_abstract", "now")],
            P2: [make_link(BASE + "priority", "arxiv_abstract", "now", "project")],
        }
        with patch.object(project_page, "REQUEST_CAP", 1):
            records, stats = project_page.collect([paper(), paper(P2)], links, client, 1)
        self.assertEqual(calls[0][4], "/priority")
        self.assertEqual(budget.total, 1)
        self.assertEqual(records[P1]["pages"][0]["status"], "budget_exhausted")
        self.assertEqual(records[P2]["links"][0]["url"], "https://github.com/robot/new")
        self.assertEqual(stats["status"], "partial")

    def test_project_rate_limit_stays_local_to_that_host(self):
        def router(host, _path):
            if host == "robot.example":
                return WebReply(status=429, headers={"Retry-After": "3600"})
            return WebReply(b'<a href="https://github.com/robot/new">Code</a>')

        budget, client, calls = fake_project(router)
        sources = {P1: [make_link(url, "arxiv_comment", "now", "project") for url in (
            BASE + "first", BASE + "second", "https://other.example/project",
        )]}
        records, stats = project_page.collect([paper()], sources, client, 1)
        self.assertEqual([row["status"] for row in records[P1]["pages"]],
                         ["rate_limited", "rate_limited", "parsed"])
        self.assertEqual(stats["http_visited_pages"], 2)
        self.assertEqual([call[0] for call in calls], ["robot.example", "other.example"])
        self.assertEqual(budget.stats()["rate_limits"], 1)

    def test_resource_roles_preserve_candidates_without_counting_references_as_own_resources(self):
        pages = {
            "/ambiguous": b"""
              <a href="./overview">Model</a>
              <a href="./navigation">Dataset</a>
              <a href="https://arxiv.org/abs/2612.10001">Model</a>
              <a href="https://doi.org/10.1000/paper">Dataset</a>
              <a href="https://openreview.net/forum?id=paper">Data</a>
              <a href="https://huggingface.co/papers/2612.10001">Model Paper</a>
              <a href="https://huggingface.co/models?search=robot">Models</a>
              <div>Base model: <a href="https://huggingface.co/another/base">Weights</a></div>
              <a href="https://huggingface.co/another/base/tree/main">Model</a>
              <p>Reference dataset: <a href="https://huggingface.co/datasets/another/bench">Data</a></p>
              <a href="https://github.com/another/lib">Code dependency</a>
              <a href="https://huggingface.co/another/reproduction">Third-party Model</a>
            """,
            "/resources": b"""
              <a href="https://huggingface.co/lab/robot">Model</a>
              <a href="https://huggingface.co/datasets/lab/robot">Dataset</a>
              <a href="./release/policy.safetensors">Weights</a>
              <a href="./release/rollouts.parquet">Dataset</a>
            """,
        }
        _, client, calls = fake_project(lambda _, path: WebReply(pages[path]))
        sources = {pid: [make_link(BASE + name, "arxiv_comment", "now", "project")]
                   for pid, name in ((P1, "ambiguous"), (P2, "resources"))}
        records, stats = project_page.collect([paper(), paper(P2)], sources, client, 1)
        ambiguous = [item["evidence"][0] for item in records[P1]["links"]]
        self.assertEqual([(e["resource_type"], e["resource_role"]) for e in ambiguous], [
            ("unknown", "unknown"), ("unknown", "unknown"),
            ("reference", "reference"), ("reference", "reference"),
            ("reference", "reference"), ("reference", "reference"),
            ("unknown", "unknown"), ("model", "base_model"), ("dataset", "reference"),
            ("github_repository", "dependency"), ("model", "third_party"),
        ])
        self.assertEqual([e.get("candidate_resource_type") for e in ambiguous[:6]],
                         ["model", "dataset", None, None, None, None])
        self.assertEqual([e["resource_role"] for e in records[P1]["links"][7]["evidence"]],
                         ["base_model", "paper_resource_candidate"])
        released = [item["evidence"][0] for item in records[P2]["links"]]
        self.assertEqual([e["resource_type"] for e in released], ["model", "dataset", "model", "dataset"])
        self.assertTrue(all(e["resource_role"] == "paper_resource_candidate"
                            and e["association_status"] == "unverified" for e in released))
        self.assertEqual(stats["coverage_gain"], {"github_repository": 1, "model": 2, "dataset": 2})
        self.assertEqual(stats["paper_resource_candidate_coverage"],
                         {"github_repository": 0, "model": 1, "dataset": 1, "code": 0})
        self.assertEqual([call[4] for call in calls], ["/ambiguous", "/resources"])


class ProjectCompletionTests(TestCase):
    def run_signals(self, papers, html_by_path, *, enabled=True, max_requests=1000):
        def api(_, url, kwargs):
            host = urlsplit(url).hostname
            if host == "export.arxiv.org":
                return Reply(atom([(p["id"] + "v1", None) for p in papers]))
            if host == "huggingface.co":
                return Reply([] if kwargs["params"]["p"] else [{"paper": {"id": p["id"]}} for p in papers])
            if host == "api.alphaxiv.org":
                request = kwargs["json"]
                if request["method"] == "notifications/initialized":
                    return Reply(b"", status=202)
                payload = {
                    "initialize": {"protocolVersion": "2025-06-18", "capabilities": {}},
                    "tools/list": {"tools": [{"name": "get_hot_feed"}]},
                    "tools/call": {"structuredContent": {"items": []}},
                }
                return rpc(request, payload[request["method"]])
            if url == radar.CURATED:
                return Reply({"items": []})
            if url == radar.PICKS:
                return Reply(b'<feed xmlns="http://www.w3.org/2005/Atom"/>')
            self.fail(f"Unexpected API request {url}")

        calls = []

        def factory(budget):
            self.assertTrue(enabled)
            return project_page.ProjectClient(
                budget, resolver=lambda *_a, **_kw: resolve(["93.184.216.34"]),
                connection_factory=lambda host, addr, timeout: WebConnection(
                    host, addr, timeout, lambda _, path: html_by_path[path], calls),
            )

        defaults = Config()
        providers = defaults.providers + ((project_page.NAME,) if enabled else ())
        transport = Transport(api)
        run = collect_signals(papers, {}, Config(hf_lookback_days=1, max_requests=max_requests,
                                                 providers=providers, max_workers=1),
                              alpha_key="mock-alpha-key", session_factory=lambda: transport, project_client_factory=factory)
        self.assertTrue(all(run["providers"][name]["status"] in {"success", "not_checked"}
                            for name in defaults.providers))
        return run, calls

    def test_all_project_pages_failed_even_though_the_base_checks_completed(self):
        inputs = [paper(abstract=f"Project page: {BASE}missing"),
                  paper(P2, abstract="Project page: https://127.0.0.1/private")]
        run, calls = self.run_signals(inputs, {"/missing": WebReply(status=503)})
        self.assertEqual(run["status"], "partial")
        self.assertEqual(run["providers"]["project_page"]["status"], "error")
        self.assertEqual(run["stats"]["fully_checked"], 0)
        self.assertEqual(run["stats"]["project_page_checks"], {"complete": 0, "no_candidates": 0, "incomplete": 2})
        self.assertEqual([p["project_page"]["pages"][0]["status"] for p in run["papers"]], ["http_error", "unsafe_target"])
        self.assertEqual(len(calls), 1)

    def test_partial_project_pages_require_all_candidates_per_paper(self):
        inputs = [paper(abstract=f"Project page: {BASE}good. Project page: {BASE}bad"),
                  paper(P2, abstract=f"Project page: {BASE}good"), paper(P3)]
        run, calls = self.run_signals(inputs, {"/good": WebReply(b"<html/>"), "/bad": WebReply(status=404)})
        self.assertEqual(run["status"], "partial")
        self.assertEqual(run["stats"]["fully_checked"], 2)
        self.assertEqual(run["stats"]["project_page_checks"], {"complete": 1, "no_candidates": 1, "incomplete": 1})
        self.assertEqual([p["project_page"]["status"] for p in run["papers"]], ["incomplete", "complete", "no_candidates"])
        self.assertEqual(run["papers"][1]["project_page"]["pages"][0]["status"], "no_resources")
        self.assertEqual(len(calls), 2)

    def test_no_project_candidates_complete_without_requesting_pages(self):
        run, calls = self.run_signals([paper()], {})
        self.assertEqual(run["status"], "complete")
        self.assertEqual(run["stats"]["fully_checked"], 1)
        self.assertEqual(run["stats"]["project_page_checks"], {"complete": 0, "no_candidates": 1, "incomplete": 0})
        self.assertEqual(run["providers"]["project_page"]["status"], "not_checked")
        self.assertEqual(calls, [])

    def test_project_page_opt_out_preserves_base_completion(self):
        run, calls = self.run_signals([paper(abstract=f"Project page: {BASE}unchecked")], {}, enabled=False)
        self.assertEqual(run["status"], "complete")
        self.assertEqual(run["stats"]["fully_checked"], 1)
        self.assertNotIn("project_page_checks", run["stats"])
        self.assertNotIn("project_page", run["providers"])
        self.assertEqual(calls, [])

    def test_project_budgets_and_page_limit_leave_incomplete_records(self):
        papers = [paper(abstract=f"Project page: {BASE}first"),
                  paper(P2, abstract=f"Project page: {BASE}second")]
        for limit, cause in (("REQUEST_CAP", "budget_exhausted"), ("PAGE_CAP", "page_limit")):
            with self.subTest(limit=limit), patch.object(project_page, limit, 1):
                run, calls = self.run_signals(papers, {"/first": WebReply(b"<html/>")})
                self.assertEqual(run["status"], "partial")
                self.assertEqual(run["stats"]["fully_checked"], 1)
                row = run["papers"][1]["project_page"]
                self.assertEqual((row["status"], row["pages"][0]["status"]), ("incomplete", cause))
                self.assertEqual(len(calls), 1)
        baseline, _ = self.run_signals(papers, {}, enabled=False)
        run, calls = self.run_signals(papers, {"/first": WebReply(b"<html/>")},
                                      max_requests=baseline["stats"]["http_requests"] + 1)
        self.assertEqual(run["stats"]["budget_exhausted"], "requests")
        self.assertEqual(run["stats"]["fully_checked"], 1)
        self.assertEqual(run["papers"][1]["project_page"]["pages"][0]["status"], "budget_exhausted")
        self.assertEqual(len(calls), 1)

    def test_script_and_paper_reference_do_not_complete_the_page_check(self):
        page = b'<script>build();</script><a href="https://arxiv.org/abs/2612.10001">Model Paper</a>'
        run, _ = self.run_signals([paper(abstract=f"Project page: {BASE}dynamic")], {"/dynamic": WebReply(page)})
        self.assertEqual(run["status"], "partial")
        self.assertEqual(run["stats"]["fully_checked"], 0)
        self.assertEqual(run["providers"]["project_page"]["possible_dynamic_pages"], 1)
        self.assertEqual(run["providers"]["project_page"]["completed_pages"], 0)
        self.assertEqual(run["papers"][0]["project_page"]["pages"][0]["status"], "possible_dynamic")
        self.assertEqual(run["providers"]["project_page"]["coverage_gain"], {"github_repository": 0, "model": 0, "dataset": 0})
        self.assertIn('"incomplete": 1', summary(run))


class AssociationTests(TestCase):
    def test_multiline_implementation_vs_bare_citation_and_name_only(self):
        p = paper(title="RobotFlow: Generative Robot Action Modeling")
        data = {"full_name": "org/robotflow", "description": "A manipulation framework"}
        readme = f"This repository contains the implementation.\nPaper: https://arxiv.org/abs/{P1}"
        self.assertEqual(github.legacy_relation(p, readme, data)[0], "unverified")
        self.assertEqual(github.enhanced_relation(p, readme, data, [])[:3],
                         ("verified", "paper_implementation_candidate", "strong"))
        citation = f"## References\nOur code for another benchmark.\nCitation: https://arxiv.org/abs/{P1}"
        self.assertEqual(github.enhanced_relation(p, citation, data, [])[:2], ("unverified", "paper_related"))
        self.assertEqual(github.enhanced_relation(p, "", data, [])[:3], ("unverified", "unknown", "weak"))
        self.assertEqual(github.enhanced_relation(
            p, f"Implementation for https://arxiv.org/pdf/{P1}v2.pdf", data, [],
        )[0], "verified")

    def test_conflict_and_third_party_identities(self):
        p = paper()
        readme = f"Unofficial implementation for https://arxiv.org/abs/{P1}"
        self.assertEqual(github.enhanced_relation(p, readme, {}, [])[:4],
                         ("verified", "third_party", "strong", "third_party_claimed"))
        links = [{"source": "arxiv_comment", "link_role_hint": "official_code"}]
        self.assertEqual(github.enhanced_relation(p, readme, {}, links)[:4],
                         ("unverified", "paper_related", "conflicting", "unknown"))
        readme = f"Implementation for https://arxiv.org/abs/{P1}"
        self.assertEqual(github.enhanced_relation(p, readme, {"description": "A website template"}, [])[:3],
                         ("unverified", "paper_related", "conflicting"))
        self.assertEqual(github.enhanced_relation(p, "", {"description": "Upstream dependency"}, [])[:2],
                         ("rejected", "dependency"))
        self.assertEqual(github.enhanced_relation(p, "This repository is an upstream dependency.", {}, [])[:2],
                         ("rejected", "dependency"))
        mismatch = [{"source": "project_page", "paper_match": "conflicting_arxiv_id", "link_role_hint": "code"}]
        self.assertEqual(github.enhanced_relation(p, readme, {}, mismatch)[:3],
                         ("unverified", "paper_related", "conflicting"))

    def test_ortho2policy_s1_evidence_regression(self):
        title = "Ortho2Policy: Two-Step 3D Manipulation through Orthogonal Coarse-to-Fine Generation"
        p = paper("2612.10646", title=title)
        url = "https://github.com/genius-horse/Ortho2Policy"
        evidence = [*text_links("Code is available at " + url, "arxiv_abstract", "now")[0]["evidence"],
                    *text_links("21 figures. Code: " + url, "arxiv_comment", "now")[0]["evidence"]]
        readme = ("# Ortho2Policy\n\n**Two-Step 3D Manipulation through Orthogonal Coarse-to-Fine Generation**\n\n"
                  "![Method overview](media/framework.png)\n\nThe implementation includes training code.")
        metadata = {"full_name": "genius-horse/Ortho2Policy", "description": "Robot manipulation framework"}
        self.assertEqual(github.legacy_relation(p, readme, metadata)[:2], ("rejected", "dependency"))
        self.assertEqual(github.enhanced_relation(p, readme, metadata, evidence)[:4],
                         ("verified", "paper_implementation_candidate", "strong", "unknown"))

    def test_opt_in_pipeline_preserves_five_providers_and_pinned_archive_hashes(self):
        archive = Path(__file__).resolve().parents[1] / "data/arxiv/2026-12-08.json"
        candidates, provenance = load_archive(archive)
        selected = candidates[0]["id"]

        def api(_, url, kwargs):
            if url.endswith("/daily_papers"):
                if kwargs["params"]["p"]:
                    return Reply([])
                return Reply([{"paper": {"id": selected, "projectPage": BASE + "project/"}}])
            if url.endswith("/repos/found/repo"):
                return Reply(repo("found/repo", 0))
            if url.endswith("/repos/found/repo/readme"):
                content = f"Implementation for the paper:\nhttps://arxiv.org/abs/{selected}"
                return Reply({"encoding": "base64", "content": base64.b64encode(content.encode()).decode()})
            return Reply(status=404)

        calls = []
        html = f'<meta name="citation_arxiv_id" content="{selected}"><a href="https://github.com/found/repo">Code</a>'

        def factory(budget):
            return project_page.ProjectClient(
                budget, resolver=lambda *_a, **_kw: resolve(["93.184.216.34"]),
                connection_factory=lambda host, addr, timeout: WebConnection(
                    host, addr, timeout, lambda h, p: WebReply(html.encode() if h == "robot.example" else b"<html/>"), calls),
            )

        transport = Transport(api)
        with patch("paper_signal_sources.http_utils.time.sleep"):
            run = collect_signals(
                candidates, provenance, Config(hf_lookback_days=1, hf_max_paper_requests=0,
                                               providers=Config().providers + ("project_page",)),
                session_factory=lambda: transport, project_client_factory=factory,
            )
        self.assertEqual(run["stats"]["signal_records"], 263)
        expected = load_candidates(archive)
        self.assertEqual(run["inputs"], [
            {"id": p["id"], "title_sha256": digest(p["title"].encode()), "abstract_sha256": digest(p["abstract"].encode())}
            for p in expected
        ])
        self.assertTrue(set(Config().providers).issubset(run["providers"]))
        item = run["papers"][0]["github"]["repository_candidates"][0]
        self.assertEqual((item["repository_key"], item["association_status"]), ("found/repo", "verified"))
        self.assertEqual(item["legacy_association_status"], "unverified")
        self.assertEqual(run["providers"]["project_page"]["coverage_gain"]["github_repository"], 1)
        self.assertGreaterEqual(run["stats"]["github"]["association_comparison"]["changed"], 1)
        self.assertIn("Project pages", summary(run))
        self.assertEqual(len([call for call in transport.calls if call[1].endswith("/repos/found/repo")]), 1)
        self.assertEqual(run["stats"]["http_requests"], len(transport.calls) + len(calls))
