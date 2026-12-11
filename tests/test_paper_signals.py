import base64
from collections import Counter
from datetime import date
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

import requests
from requests.structures import CaseInsensitiveDict

from arxiv_collector import parse_atom
from paper_filter import load_candidates
from paper_signal_sources import alphaxiv, arxiv, github, huggingface, radar
from paper_signal_sources.http_utils import HttpBudget, SourceError
from paper_signal_sources.resources import combine_links, github_key, make_link, text_links
from paper_signals import Config, collect_signals, digest, load_archive, main, save_signals, summary

P1, P2, P3 = "2612.10001", "2612.10002", "2612.10003"


def paper(pid=P1, **fields):
    return {"id": pid, "title": "Robot Action Model " + pid, "abstract": "Test abstract", "version": 1,
            "announcement_date": "2026-12-08", "announcement_type": "new", **fields}


class Reply:
    def __init__(self, value=None, status=200, headers=None, extra=None):
        self.body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.status_code = status
        self.headers = CaseInsensitiveDict(headers or {})
        self.extra = extra

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, _):
        yield self.body
        if self.extra:
            self.extra()


class Transport:
    def __init__(self, router):
        self.router = router
        self.calls = []
        self.lock = Lock()

    def request(self, method, url, **kwargs):
        with self.lock:
            self.calls.append((method, url, kwargs))
        return self.router(method, url, kwargs)

    def close(self):
        pass


def atom(rows):
    entries = []
    for pid, comment in rows:
        detail = f"<arxiv:comment>{escape(comment)}</arxiv:comment>" if comment else ""
        entries.append(f"<entry><id>https://arxiv.org/abs/{pid}</id>{detail}</entry>")
    return ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">'
            + "".join(entries) + "</feed>").encode()


def rpc(request, result, headers=None):
    return Reply({"jsonrpc": "2.0", "id": request["id"], "result": result}, headers=headers)


def repo(full_name, stars, **extra):
    return {"id": 314, "full_name": full_name, "stargazers_count": stars,
            "description": "Robot policy", "archived": False, "fork": False, **extra}


class PaperSignalTests(unittest.TestCase):
    def setUp(self):
        patcher = patch("paper_signal_sources.http_utils.time.sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def budget(self, router, requests_max=1000, runtime=900):
        transport = Transport(router)
        budget = HttpBudget(requests_max, runtime, 15, session_factory=lambda: transport)
        self.addCleanup(budget.close)
        return budget, transport

    def test_canonical_url_and_resource_sources(self):
        for url in ("https://github.com/Owner/Repo/tree/main", "https://github.com/Owner/Repo.git/",
                    "https://github.com/owner/repo?tab=readme#hello", "https://github.com/Owner/Repo)."):
            self.assertEqual(github_key(url), "owner/repo")
        for path in ("owner", "topics/robotics", "login/foo", "sponsors/owner", "marketplace/a",
                     "owner/repositories", "owner/..", "user%40name/x"):
            self.assertIsNone(github_key("https://github.com/" + path))
        links = text_links(
            "https://github.com/Owner/Repo). Project page: https://robot.example/p. "
            "https://huggingface.co/x/y https://huggingface.co/datasets/a/b https://normal.example",
            "arxiv_abstract", "now",
        )
        links.append(make_link("https://github.com/owner/repo/tree/main", "huggingface", "later"))
        all_links = combine_links(links)
        self.assertEqual([link["type"] for link in all_links], ["github_repository", "project", "model", "dataset", "unknown"])
        self.assertEqual(all_links[0]["sources"], ["arxiv_abstract", "huggingface"])
        self.assertEqual(len(all_links[0]["evidence"]), 2)
        self.assertIsNone(make_link("https://user:key@github.com/owner/repo", "x", "now"))
        self.assertNotIn("abc", make_link("https://a.example/file?access_token=abc", "x", "now")["url"])

    def test_arxiv_batched_comments_versions_and_author_claims(self):
        def server(_, url, kwargs):
            ids = kwargs["params"]["id_list"].split(",")
            self.assertLessEqual(len(ids), 50)
            return Reply(atom([(f"{value.split('v')[0]}v2",
                                "Accepted at RSS 2026 (Oral). Project page: https://lab.example/x" if value.startswith(P1) else None)
                               for value in ids]))

        budget, transport = self.budget(server)
        records, info, _ = arxiv.collect([paper(P1)] + [paper(f"2612.{i:05}") for i in range(50)],
                                         budget.source("arxiv", "export.arxiv.org", 10, interval=3))
        self.assertEqual(len(transport.calls), 2)
        self.assertTrue(records[P1]["version_mismatch"])
        self.assertEqual(records[P1]["observed_version"], 2)
        self.assertEqual(records[P1]["venue_claim"]["year"], 2026)
        self.assertEqual(records[P1]["venue_claim"]["presentation"], "oral")
        self.assertEqual(records[P1]["links"][0]["type"], "project")
        self.assertEqual(records["2612.00000"]["comment_status"], "not_available")
        self.assertEqual(info["api_supplemented"], 51)
        for comment in ("submitted to RSS 2026", "under review at RSS", "Accepted at CVPR 2026 Workshop"):
            self.assertIsNone(arxiv.venue_claim(comment))
        raw = atom([(P1 + "v1", "text")]).replace(b"</entry>", b"<arxiv:journal_ref>Journal</arxiv:journal_ref></entry>")
        self.assertEqual(parse_atom(raw)[P1, 1]["journal_ref"], "Journal")

    def test_hf_pages_repetition_exact_lookup_and_missing_values(self):
        external = [{"paper": {"id": f"2612.{i:05d}", "upvotes": 1}} for i in range(99)]
        filler = [{"paper": {"id": P1 + "v2", "upvotes": 0}}] + external

        def server(_, url, kwargs):
            if url.endswith("daily_papers"):
                if kwargs["params"]["date"] == "2026-12-08":
                    return Reply(filler)
                return Reply([])
            if url.endswith(P2):
                return Reply({"paper": {"id": P2, "githubRepo": "https://github.com/org/repo"},
                              "projectPage": "https://project.example", "linkedModels": [{"id": "org/model"}],
                              "linkedDatasets": [{"id": "org/dataset"}]})
            if url.endswith(P3):
                return Reply(status=404)
            return Reply({"id": "2612.99999"})

        p4, p5 = "2612.10004", "2612.10005"
        budget, transport = self.budget(server)
        records, info, outside = huggingface.collect(
            [paper(pid) for pid in (P1, P2, P3, p4, p5)], budget.source("hf", "huggingface.co", 20),
            days=2, paper_limit=3, workers=2, today=date(2026, 12, 8),
        )
        self.assertEqual([d["pages"] for d in info["query_dates"]], [2, 1])
        self.assertEqual(records[P1]["upvotes"], 0)
        self.assertEqual(records[P1]["version"], 2)
        self.assertEqual(records[P2]["source"], "paper_info")
        self.assertEqual(info["query_dates"][0]["status"], "repeated_page")
        self.assertEqual(records[P2]["daily_feed_status"], "error")
        self.assertIsNone(records[P2]["upvotes"])
        self.assertEqual(records[P2]["projectPage"], "https://project.example")
        self.assertEqual(records[P2]["model_urls"], ["https://huggingface.co/org/model"])
        self.assertEqual(records[P2]["dataset_urls"], ["https://huggingface.co/datasets/org/dataset"])
        self.assertEqual(records[P3]["paper_status"], "not_found")
        self.assertEqual(records[p4]["error"], "id_mismatch")
        self.assertEqual(records[p5]["paper_status"], "not_checked")
        self.assertEqual(len(outside), 99)
        self.assertEqual(len(transport.calls), 6)

    def test_hf_budget_and_failed_daily_are_not_negative_evidence(self):
        budget, _ = self.budget(lambda *_: Reply(status=503), requests_max=1)
        records, info, _ = huggingface.collect([paper()], budget.source("hf", "huggingface.co", 2),
                                               days=2, paper_limit=1, workers=1)
        self.assertEqual(info["status"], "error")
        self.assertEqual(records[P1]["paper_status"], "budget_exhausted")
        self.assertNotEqual(records[P1]["daily_feed_status"], "not_in_daily_feed")
        self.assertIsNone(records[P1]["upvotes"])

    def test_github_identity_reuse_redirect_and_readme_evidence(self):
        calls = Counter()

        def server(_, url, kwargs):
            path = urlsplit(url).path
            calls[path] += 1
            if path.endswith("/old"):
                return Reply(status=301, headers={"Location": "/repos/org/new"})
            if path.endswith("/new"):
                return Reply(repo("Org/New", 0))
            if path.endswith("/new/readme"):
                readme = f"Official implementation for https://arxiv.org/abs/{P1}\nCitation: arXiv:{P2}"
                return Reply({"content": base64.b64encode(readme.encode()).decode(), "encoding": "base64"})
            if path.endswith("/missing"):
                return Reply(status=404)
            return Reply(repo("Org/Other", None, id=11, description="Shared software toolkit")) if not path.endswith(
                "/readme") else Reply({"content": "IyBFbXB0eQ==", "encoding": "base64"})

        budget, _ = self.budget(server)
        links = {
            P1: [make_link(f"https://github.com/org/{item}", "arxiv_abstract", "now")
                 for item in ("old", "new", "missing", "other")],
            P2: [make_link("https://github.com/ORG/new", "huggingface", "now")],
        }
        result, _, repos = github.collect([paper(), paper(P2)], links, budget.source("github", "api.github.com", 20))
        self.assertEqual(calls["/repos/org/new"], 1)
        self.assertEqual(calls["/repos/org/new/readme"], 1)
        self.assertEqual(repos["org/new"]["stars"], 0)
        self.assertIsNone(repos["org/missing"]["stars"])
        self.assertEqual(repos["org/missing"]["status"], "not_found_or_inaccessible")
        self.assertIsNone(repos["org/other"]["stars"])
        by_repo = {r["repository_key"]: r for r in result[P1]["repository_candidates"]}
        self.assertEqual(by_repo["org/new"]["association_status"], "verified")
        self.assertEqual(by_repo["org/new"]["role"], "paper_implementation_candidate")
        self.assertEqual(by_repo["org/other"]["legacy_role"], "dependency")
        self.assertEqual(by_repo["org/other"]["legacy_association_status"], "rejected")
        self.assertEqual(by_repo["org/other"]["role"], "unknown")
        self.assertEqual(by_repo["org/other"]["association_status"], "unverified")
        self.assertEqual(result[P2]["repository_candidates"][0]["association_status"], "unverified")
        self.assertEqual(github.relation(paper(), f"Project page template. Citation: {P1}", {})[:2],
                         ("rejected", "paper_related"))

    def test_github_token_fallback_and_cross_origin_redirect(self):
        def server(_, url, kwargs):
            if url.endswith("/repo"):
                if kwargs["headers"].get("Authorization"):
                    return Reply(status=403)
                return Reply(repo("org/repo", 7))
            return Reply(status=302, headers={"Location": "https://elsewhere.test/catch"})

        budget, transport = self.budget(server)
        source = budget.source("github", "api.github.com", 20, token="test-token")
        records, _, repositories = github.collect(
            [paper()], {P1: [make_link("https://github.com/org/repo", "arxiv_abstract", "now")]}, source
        )
        self.assertEqual(repositories["org/repo"]["token_status"], "permission_error")
        self.assertEqual(repositories["org/repo"]["readme_status"], "unsafe_redirect")
        self.assertEqual(len(records[P1]["repository_candidates"]), 1)
        self.assertEqual(len(transport.calls), 3)
        self.assertNotIn("Authorization", transport.calls[-1][2]["headers"])

    def test_alphaxiv_mcp_protocol_feed_ranks_and_limits(self):
        items = [{"type": "blog", "universal_paper_id": "foo"}, {"universal_paper_id": P1},
                 {"universal_paper_id": P2}, {"universal_paper_id": P1 + "v2"}, {"universal_paper_id": "garbage"}]
        items += [{"universal_paper_id": f"2612.{n:05d}"} for n in range(196)]

        def server(method, url, kwargs):
            self.assertEqual(method, "POST")
            request = kwargs["json"]
            if request["method"] == "initialize":
                return rpc(request, {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}},
                           {"Mcp-Session-Id": "session-id"})
            self.assertEqual(kwargs["headers"]["Mcp-Session-Id"], "session-id")
            self.assertEqual(kwargs["headers"]["MCP-Protocol-Version"], "2025-06-18")
            if request["method"] == "notifications/initialized":
                self.assertNotIn("id", request)
                return Reply(b"", status=202)
            if request["method"] == "tools/list":
                return rpc(request, {"tools": [{"name": "get_hot_feed"}]})
            self.assertEqual(request["params"], {"name": "get_hot_feed", "arguments": {"limit": 200}})
            packet = {"jsonrpc": "2.0", "id": request["id"], "result": {"structuredContent": {"items": items}}}
            return Reply(("data: " + json.dumps(packet) + "\n\n").encode(), headers={"Content-Type": "text/event-stream"},
                         extra=lambda: self.fail("SSE should stop after its RPC response"))

        budget, transport = self.budget(server)
        result, info, outside = alphaxiv.collect([paper(), paper(P3)],
                                                budget.source("alpha", "api.alphaxiv.org", 10, token="alpha-key"))
        self.assertEqual(len(transport.calls), 4)
        self.assertEqual(info["actual_returned_count"], 201)
        self.assertEqual(info["entries"][0]["status"], "non_arxiv")
        self.assertEqual(info["entries"][4]["status"], "unverified_id")
        self.assertEqual(result[P1]["hot_rank"], 2)
        self.assertIsNone(result[P1]["likes"])
        self.assertEqual(result[P3]["hot_feed_status"], "not_in_feed")
        self.assertEqual(outside[0]["id"], P2)
        self.assertEqual(len(outside), 197)

    def test_alphaxiv_missing_key_error_and_empty_feed(self):
        budget, transport = self.budget(lambda *_: Reply(status=401))
        missing, info, _ = alphaxiv.collect([paper()], budget.source("alpha", "api.alphaxiv.org", 10))
        self.assertEqual(info["status"], "skipped_missing_credentials")
        self.assertEqual(missing[P1]["hot_feed_status"], "not_checked")
        self.assertEqual(transport.calls, [])
        error, info, _ = alphaxiv.collect([paper()], budget.source("alpha", "api.alphaxiv.org", 10, token="key"))
        self.assertEqual(error[P1]["hot_feed_status"], "error")
        self.assertEqual(info["authentication"], "authentication_error")
        self.assertEqual(alphaxiv.feed_items({"content": [{"type": "text", "text": "[]"}]}), [])
        with self.assertRaisesRegex(SourceError, "mcp_tool_error"):
            alphaxiv.feed_items({"isError": True})

    def test_radar_curated_picks_and_partial_failure(self):
        items = {"items": [{"arxiv": P1, "code": ["https://github.com/org/repo"], "topics": ["vla"]},
                           {"arxiv": P2, "rating": 1, "added": "2026-11-01"}]}
        body = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Another</title>'
                f'<id>https://embodied-ai-radar.com/e/arxiv-{P1}.html</id><updated>2026-12-08T00:00:00Z</updated></entry>'
                f'<entry><id>https://hu-zlatan.github.io/embodied-ai-radar/e/arxiv-{P3}.html</id></entry></feed>').encode()
        for curated in (items, {"unexpected": True}):
            budget, _ = self.budget(lambda _, url, __: Reply(curated) if url == radar.CURATED else Reply(body))
            records, info, outside = radar.collect([paper(), paper(P2)],
                                                   budget.source("radar", "embodied-ai-radar.com", 10, redirect_hosts=("hu-zlatan.github.io",)))
            self.assertTrue(records[P1]["in_recent_picks"])
            self.assertFalse(records[P2]["in_recent_picks"])
            self.assertIsNone(records[P1]["rating"])
            self.assertEqual(outside[0]["id"], P3)
            self.assertEqual(info["picks_coverage"]["first_added_date"], "2026-12-08")
            self.assertEqual(info["status"], "success" if curated is items else "partial")
            self.assertIs(records[P2]["in_curated"], True if curated is items else None)

    def test_radar_uses_curated_slug_and_preserves_trusted_source_url(self):
        official = "https://embodied-ai-radar.com/e/robot-paper.html"
        legacy = "https://hu-zlatan.github.io/embodied-ai-radar/e/robot-paper.html"
        unknown = "https://embodied-ai-radar.com/e/unknown.html"
        items = {"items": [{"arxiv": P1, "id": "robot-paper", "page": official}]}

        def server(_, url, __):
            if url == radar.CURATED:
                return Reply(items)
            atom = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>{legacy}</id></entry>'
                    f'<entry><id>{unknown}</id></entry>'
                    f'<entry><id>https://foreign.invalid/e/arxiv-{P2}.html</id></entry></feed>')
            return Reply(atom.encode())

        budget, _ = self.budget(server)
        records, info, _ = radar.collect([paper(), paper(P2)], budget.source("radar", "embodied-ai-radar.com", 10))
        self.assertTrue(records[P1]["in_recent_picks"])
        self.assertEqual(records[P1]["source_url"], legacy)
        self.assertIsNone(records[P2]["in_recent_picks"])
        self.assertEqual(info["picks_unmapped_entries"], 2)
        self.assertEqual(info["picks_status"], "partial_unmapped_entries")

    def test_radar_legacy_redirect_and_nonempty_unparsed_feed_diagnostic(self):
        previous = "https://hu-zlatan.github.io/embodied-ai-radar/picks.xml"
        official = "https://embodied-ai-radar.com/picks.xml"
        body = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                b'<id>https://embodied-ai-radar.com/e/unknown.html</id></entry></feed>')
        calls = Counter()

        def server(_, url, kwargs):
            calls[url] += 1
            self.assertNotIn("Authorization", kwargs["headers"])
            if url == radar.CURATED:
                return Reply({"items": []})
            if url == official and calls[url] == 1:
                return Reply(status=404)
            if url == previous:
                return Reply(status=301, headers={"Location": official})
            return Reply(body)

        budget, transport = self.budget(server)
        records, info, _ = radar.collect(
            [paper()], budget.source("radar", "embodied-ai-radar.com", 10, redirect_hosts=("hu-zlatan.github.io",))
        )
        self.assertEqual(info["picks_url"], official)
        self.assertEqual(info["picks_status"], "unparsed_entries")
        self.assertIn("No Atom entries", info["picks_diagnostic"])
        self.assertEqual(info["picks_total"], 1)
        self.assertIsNone(records[P1]["in_recent_picks"])
        self.assertEqual(len(transport.calls), 4)

    def test_github_boolean_fields_preserve_only_actual_booleans(self):
        for values, expected in (
            ({"archived": True, "fork": False}, (True, False)),
            ({"archived": False, "fork": True}, (False, True)),
            ({}, (None, None)),
            ({"archived": "false", "fork": 1}, (None, None)),
        ):
            with self.subTest(values=values):
                data = repo("org/repo", 0)
                del data["archived"], data["fork"]
                data.update(values)
                budget, _ = self.budget(lambda *_: Reply(data))
                _, record, _ = github.lookup("org/repo", budget.source("github", "api.github.com", 3))
                self.assertIs(record["archived"], expected[0])
                self.assertIs(record["fork"], expected[1])

    def test_hf_short_pages_continue_and_page_cap_preserves_incomplete_status(self):
        for truncated in (False, True):
            with self.subTest(truncated=truncated):
                def server(_, url, kwargs):
                    page = kwargs["params"]["p"]
                    pid = [P1, P2, "2612.20003", "2612.20004", "2612.20005"][page]
                    return Reply([] if page >= 2 and not truncated else [{"paper": {"id": pid, "upvotes": 0}}])

                budget, transport = self.budget(server)
                records, info, _ = huggingface.collect(
                    [paper(P1), paper(P2), paper(P3)], budget.source("hf", "huggingface.co", 20),
                    days=1, paper_limit=0, workers=1, today=date(2026, 12, 8),
                )
                self.assertEqual(len(transport.calls), 5 if truncated else 3)
                self.assertEqual(records[P2]["daily_feed_status"], "found")
                self.assertEqual(info["query_dates"][0]["end_reason"], "page_limit" if truncated else "empty_page")
                self.assertIs(info["query_dates"][0]["complete"], not truncated)
                self.assertEqual(records[P3]["daily_feed_status"], "error" if truncated else "not_in_daily_feed")

    def test_provider_failures_stop_new_work_and_other_sources_continue(self):
        def server(_, url, kwargs):
            if url.endswith("/api/daily_papers"):
                return Reply([] if kwargs["params"]["p"] else [{"paper": {"id": P1, "upvotes": 1}}])
            if url.startswith("https://huggingface.co/"):
                return Reply(status=503)
            if url == radar.CURATED:
                return Reply({"items": [{"arxiv": P1, "rating": 1}]})
            return Reply(b'<feed xmlns="http://www.w3.org/2005/Atom"/>')

        transport = Transport(server)
        run = collect_signals(
            [paper(P1)] + [paper(f"2612.{i:05}") for i in range(50)], {},
            Config(providers=("huggingface", "radar"), hf_lookback_days=1, max_workers=5),
            session_factory=lambda: transport,
        )
        self.assertEqual(run["providers"]["huggingface"]["stop_reason"], "consecutive_transport_failures:5")
        self.assertGreaterEqual(run["providers"]["huggingface"]["http_requests"], 7)
        self.assertLessEqual(run["providers"]["huggingface"]["http_requests"], 11)
        self.assertEqual(run["providers"]["huggingface"]["unfinished_queries"], 50)
        self.assertEqual(run["providers"]["huggingface"]["paper_info_unfinished"], 50)
        self.assertEqual(run["papers"][0]["huggingface"]["upvotes"], 1)
        self.assertEqual(run["providers"]["radar"]["http_requests"], 2)
        self.assertEqual(run["papers"][0]["radar"]["rating"], 1)
        self.assertTrue(any(p["huggingface"]["paper_status"] == "not_checked" for p in run["papers"]))
        self.assertTrue(all(p["huggingface"]["paper_status"] != "not_found" for p in run["papers"]))

    def test_scope_permissions_and_404_or_429_do_not_trip_provider_streak(self):
        counts = Counter()

        def server(_, url, __):
            counts[url] += 1
            if url.endswith("/api/daily_papers"):
                return Reply(status=401)
            if url.endswith(P1):
                return Reply(status=404)
            if counts[url] == 1:
                return Reply(status=429, headers={"Retry-After": "1"})
            return Reply({"id": P2, "upvotes": 0})

        budget, _ = self.budget(server)
        http = budget.source("hf", "huggingface.co", 30)
        records, info, _ = huggingface.collect([paper(P1), paper(P2)], http, days=4, paper_limit=2, workers=1)
        self.assertEqual(counts["https://huggingface.co/api/daily_papers"], 1)
        self.assertEqual(info["query_dates"][1]["status"], "provider_stopped")
        self.assertEqual(records[P1]["paper_status"], "not_found")
        self.assertEqual(records[P2]["upvotes"], 0)
        self.assertEqual(records[P2]["daily_feed_status"], "error")
        self.assertEqual(http.counts()["stopped_paths"], {"daily_feed:anonymous": "authentication_error"})
        self.assertIsNone(http.counts()["stop_reason"])

    def test_not_found_resets_consecutive_transport_failures(self):
        sequence = iter([requests.Timeout] * 4 + [404] + [requests.ConnectionError] * 4 + [200])

        def server(*_):
            value = next(sequence)
            if isinstance(value, type):
                raise value("untrusted network details")
            return Reply({}, status=value)

        budget, transport = self.budget(server)
        http = budget.source("test", "huggingface.co", 20)
        for expected in ["timeout"] * 4 + ["not_found"] + ["connection_error"] * 4:
            with self.assertRaisesRegex(SourceError, expected):
                http.json("https://huggingface.co/test", retries=0)
        self.assertEqual(http.json("https://huggingface.co/test", retries=0), {})
        self.assertEqual(len(transport.calls), 10)
        self.assertIsNone(http.counts()["stop_reason"])
        self.assertEqual(http.counts()["unfinished_queries"], 8)

    def test_global_rate_limits_time_and_response_size(self):
        budget, transport = self.budget(lambda *_: Reply(status=429, headers={"Retry-After": "9000"}))
        hf = budget.source("hf", "huggingface.co", 20)
        with self.assertRaisesRegex(SourceError, "rate_limited"):
            hf.json("https://huggingface.co/data")
        with self.assertRaisesRegex(SourceError, "rate_limited"):
            hf.json("https://huggingface.co/next")
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(budget.stats()["rate_limits"], 1)

        budget, transport = self.budget(lambda *_: Reply(status=429), requests_max=2)
        source = budget.source("gh", "api.github.com", 20)
        with patch("paper_signal_sources.http_utils.time.monotonic", side_effect=iter(range(200))):
            with self.assertRaisesRegex(SourceError, "budget_exhausted"):
                source.json("https://api.github.com/data")
        self.assertLessEqual(len(transport.calls), 2)

        budget, _ = self.budget(lambda *_: Reply(b"123456789"))
        source = budget.source("gh", "api.github.com", 20)
        with self.assertRaisesRegex(SourceError, "response_too_large"):
            source.request("https://api.github.com/data", max_bytes=4)

        budget, transport = self.budget(lambda *_: Reply({}), runtime=1)
        with patch("paper_signal_sources.http_utils.time.monotonic", return_value=budget.deadline):
            with self.assertRaisesRegex(SourceError, "budget_exhausted"):
                budget.source("x", "api.github.com", 2).json("https://api.github.com/data")
        self.assertEqual(transport.calls, [])

    def test_fixed_263_archive_partial_run_does_not_modify_input_or_filter_hashes(self):
        root = Path(__file__).resolve().parents[1]
        pinned = "2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000:data/arxiv/2026-12-08.json"
        before = subprocess.check_output(["git", "show", pinned], cwd=root)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        archive = Path(directory.name) / "2026-12-08.json"
        archive.write_bytes(before)
        candidates, provenance = load_archive(archive)
        expected = load_candidates(archive)
        self.assertEqual(len(candidates), 263)
        self.assertEqual(provenance["archive_sha256"], digest(before))

        def server(_, url, kwargs):
            host = urlsplit(url).hostname
            if host == "export.arxiv.org":
                ids = kwargs["params"]["id_list"].split(",")
                return Reply(atom([(pid, "Project page: https://robot.example") for pid in ids]))
            if host == "huggingface.co":
                return Reply(status=503)
            if url == radar.CURATED:
                return Reply({"items": [{"arxiv": candidates[0]["id"], "rating": 0}]})
            if url == radar.PICKS:
                return Reply(b'<feed xmlns="http://www.w3.org/2005/Atom"/>')
            if url.endswith("/readme"):
                return Reply(status=404)
            return Reply(repo(urlsplit(url).path.removeprefix("/repos/"), 0, id=int(digest(url.encode())[:8], 16)))

        transport = Transport(server)
        config = Config(hf_lookback_days=1, hf_max_paper_requests=2)
        result = collect_signals(candidates, provenance, config, session_factory=lambda: transport)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["providers"]["arxiv"]["api_supplemented"], 263)
        self.assertEqual(result["providers"]["huggingface"]["status"], "error")
        self.assertEqual(result["providers"]["alphaxiv"]["status"], "skipped_missing_credentials")
        self.assertEqual(result["stats"]["signal_records"], 263)
        self.assertEqual([p["id"] for p in result["papers"]], [p["id"] for p in expected])
        self.assertEqual(result["inputs"], [
            {"id": p["id"], "title_sha256": digest(p["title"].encode()), "abstract_sha256": digest(p["abstract"].encode())}
            for p in expected
        ])
        self.assertEqual(archive.read_bytes(), before)
        self.assertIn("Fully checked: 0", summary(result))
        self.assertEqual(result["stats"]["http_requests"], len(transport.calls))
        self.assertEqual(result["stats"]["arxiv"]["nonempty_comments"], 263)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "signals.json"
            save_signals(path, result)
            self.assertEqual(json.loads(path.read_text()), json.loads(json.dumps(result)))
            with self.assertRaises(FileExistsError):
                save_signals(path, {})

    def test_cross_source_evidence_and_external_overlap(self):
        outside_id = "2612.22222"
        curated = {"items": [{"arxiv": P1, "code": ["https://github.com/ORG/Repo"], "rating": 1}]}
        picks = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>'
                 f'{radar.BASE}e/arxiv-{outside_id}.html</id></entry></feed>').encode()

        def server(_, url, kwargs):
            host = urlsplit(url).hostname
            if host == "export.arxiv.org":
                return Reply(atom([(P1 + "v1", "Code: https://github.com/org/repo/tree/main")]))
            if host == "huggingface.co":
                return Reply([] if kwargs["params"]["p"] else [
                    {"paper": {"id": P1, "githubRepo": "https://github.com/org/repo", "upvotes": 0}},
                    {"paper": {"id": outside_id, "upvotes": 1}},
                ])
            if url == radar.CURATED:
                return Reply(curated)
            if url == radar.PICKS:
                return Reply(picks)
            if host == "api.alphaxiv.org":
                request = kwargs["json"]
                if request["method"] == "initialize":
                    return rpc(request, {"protocolVersion": "2025-06-18", "capabilities": {}})
                if request["method"] == "notifications/initialized":
                    return Reply(b"", status=202)
                if request["method"] == "tools/list":
                    return rpc(request, {"tools": [{"name": "get_hot_feed"}]})
                return rpc(request, {"structuredContent": {"items": [{"universal_paper_id": P1},
                                                                       {"universal_paper_id": outside_id}]}})
            if url.endswith("/readme"):
                return Reply({"encoding": "base64", "content": base64.b64encode(
                    f"Implementation for https://arxiv.org/abs/{P1}".encode()).decode()})
            return Reply(repo("org/repo", 0, description="test-secret-key"))

        transport = Transport(server)
        run = collect_signals([paper(abstract="https://github.com/org/repo?tab=readme")], {},
                              Config(hf_lookback_days=1), github_token="test-secret-key", alpha_key="mock-alpha-key",
                              session_factory=lambda: transport)
        self.assertEqual(run["status"], "complete")
        self.assertEqual(run["stats"]["fully_checked"], 1)
        self.assertEqual(run["stats"]["external_intersections"]["huggingface+radar_recent_picks"], 1)
        self.assertEqual(run["stats"]["external_intersections"]["alphaxiv_hot+radar_recent_picks"], 1)
        [link] = run["papers"][0]["resource_links"]
        self.assertEqual(link["sources"], ["arxiv_abstract", "arxiv_comment", "huggingface", "radar_curated"])
        self.assertEqual(link["verification_status"], "verified")
        self.assertNotIn("test-secret-key", json.dumps(run))
        for _, url, kwargs in transport.calls:
            token = kwargs["headers"].get("Authorization")
            expected = {"api.github.com": "Bearer test-secret-key", "api.alphaxiv.org": "Bearer mock-alpha-key"}
            self.assertEqual(token, expected.get(urlsplit(url).hostname))

    def test_no_data_can_exit_nonzero_after_saving_and_empty_never_requests(self):
        with TemporaryDirectory() as directory:
            inp = Path(directory) / "archive.json"
            out = Path(directory) / "signals.json"
            inp.write_text(json.dumps({"papers": [paper()]}))
            transport = Transport(lambda *_: Reply(status=403))
            with patch("paper_signals.HttpBudget", side_effect=lambda *args, **kw: HttpBudget(
                *args, session_factory=lambda: transport, **kw
            )):
                self.assertEqual(main(["--input", str(inp), "--output", str(out), "--providers", "arxiv"]), 1)
            result = json.loads(out.read_text())
            self.assertEqual(result["status"], "no_valid_results")
            self.assertEqual(result["stats"]["no_signal_incomplete"], 1)
            self.assertEqual(len(result["papers"]), 1)
        self.assertEqual(collect_signals([], {}, session_factory=lambda: self.fail("network"))["status"], "empty_input")
