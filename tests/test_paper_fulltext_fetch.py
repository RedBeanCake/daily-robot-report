from contextlib import AbstractContextManager
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from requests import Timeout
from requests.structures import CaseInsensitiveDict
from urllib3.exceptions import ProtocolError

from paper_fulltext_fetch import BASE, CHUNK_SIZE, ROBOTS, FetchConfig, acquire, read_local_html, summarize_acquisition


PAPER = {"id": "2612.10001", "version": 2, "title": "Example paper"}
OTHER = {"id": "2612.10002", "version": 1, "title": "Example paper"}
HTML_URL = BASE + "/html/2612.10001v2"
PDF_URL = BASE + "/pdf/2612.10001v2"
PDF_WITH_ID = b"%PDF-1.4\n<arxiv:identifier>2612.10001v2</arxiv:identifier>\n%%EOF\n"
POLICY = b"User-agent: *\nCrawl-delay: 15\nAllow: /html\nAllow: /pdf\n"


def html(version=2, details=""):
    meta = f'<meta name="citation_arxiv_id" content="2612.10001v{version}">' if version else ""
    return (f"<html><head>{meta}</head><body><article><h1>Example paper</h1>"
            f'<div class="ltx_abstract">A study.</div><section><h2>Method</h2>'
            f"<p>Scientific paragraph unique to the private test fixture.</p>{details}</section></article></body></html>").encode()


class Clock:
    def __init__(self):
        self.value = 100

    def __call__(self):
        return self.value

    def sleep(self, delay):
        self.value += delay


class Response(AbstractContextManager):
    def __init__(self, body=b"", code=200, mime="text/html", headers=None, reader=None):
        self.status_code = code
        self.headers = CaseInsensitiveDict({"Content-Type": mime, **(headers or {})})
        self.raw = reader or BytesIO(body)

    def __exit__(self, *exc):
        pass


class Session:
    def __init__(self, clock, responses):
        self.clock, self.responses = clock, iter(responses)
        self.calls = []
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append((url, self.clock(), kwargs))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value

    def close(self):
        self.closed = True


class InterruptedRead:
    def __init__(self, clock=None):
        self.count = 0
        self.clock = clock

    def read(self, count):
        self.count += 1
        if self.clock:
            self.clock.sleep(20)
        if self.count == 1:
            return b"a" * min(count, CHUNK_SIZE)
        raise ProtocolError("disconnected")


class FetchTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.clock = Clock()
        self.cache = self.root / "cache"

    def run_fetch(self, responses, targets=(PAPER,), *, include_policy=True, **kwargs):
        policy = [Response(POLICY, mime="text/plain")] if include_policy else []
        session = Session(self.clock, policy + list(responses))
        report = acquire(targets, cache_dir=self.cache, session_factory=lambda: session,
                         gate_path=self.root / "gate", clock=self.clock, sleep=self.clock.sleep, **kwargs)
        return report, session

    def test_exact_version_url_and_private_cache(self):
        report, session = self.run_fetch([Response(html())])
        self.assertEqual([call[0] for call in session.calls], [ROBOTS, HTML_URL])
        self.assertEqual(session.calls[1][1] - session.calls[0][1], 15)
        self.assertTrue(all(call[2]["stream"] and not call[2]["allow_redirects"] for call in session.calls))
        self.assertIn("daily-robot-report-fulltext", session.calls[0][2]["headers"]["User-Agent"])
        row = report["results"][0]
        self.assertEqual(row["state"], "acquired")
        self.assertEqual(row["html"]["returned_version"], 2)
        self.assertEqual(row["html"]["structure_status"], "structural_pass")
        self.assertEqual(row["html"]["structure"]["table_nodes"], 0)
        self.assertNotIn("Scientific paragraph", json.dumps(report))
        raw = list(self.cache.glob("*.html"))
        self.assertEqual(len(raw), 1)
        self.assertTrue(raw[0].stat().st_mode & 0o077 == 0)
        cached, second = self.run_fetch([], include_policy=False)
        self.assertEqual(second.calls, [])
        self.assertEqual(cached["results"][0]["html"]["reused"], "cache")

    def test_version_mismatch_or_unverified_never_persist_document(self):
        wrong, _ = self.run_fetch([Response(html(version=1))])
        self.assertEqual(wrong["results"][0]["status"], "version_mismatch")
        self.assertEqual(wrong["results"][0]["html"]["returned_version"], 1)
        unknown, _ = self.run_fetch([Response(html(version=None))])
        self.assertEqual(unknown["results"][0]["status"], "version_unverified")
        self.assertEqual(list(self.cache.iterdir()), [])
        self.assertFalse(unknown["results"][0]["needs_pdf"])
        self.assertEqual(unknown["results"][0]["fallback_scope"], "review_required")

    def test_versioned_endpoint_caches_bytes_and_does_not_count_as_confirmed(self):
        headers = {"Link": '<https://arxiv.org/html/2612.10001>; rel="canonical"'}
        report, _ = self.run_fetch([Response(html(version=None), headers=headers)])
        row = report["results"][0]
        self.assertEqual(row["state"], "acquired")
        self.assertEqual(row["html"]["version_status"], "trusted_versioned_endpoint")
        self.assertIsNone(row["html"]["returned_version"])
        self.assertTrue(row["html"]["accepted_for_analysis"])
        summary = summarize_acquisition(report["results"])
        self.assertEqual((summary["html_version_confirmed"], summary["html_version_trusted"]), (0, 1))
        self.assertEqual(summary["html_quality_grades"], {"Q3": 1, "Q2": 0, "Q1": 0, "Q0": 0})
        self.assertEqual((summary["html_usable_for_l2"], summary["html_usable_for_l3"]), (1, 1))
        cached, session = self.run_fetch([], include_policy=False)
        self.assertEqual(session.calls, [])
        self.assertEqual(cached["results"][0]["html"]["reused"], "cache")
        self.assertTrue(cached["results"][0]["html"]["local_file_available"])
        self.cache = self.root / "new-runner"
        restored, session = self.run_fetch([], include_policy=False, previous_results=report["results"])
        self.assertEqual(session.calls, [])
        self.assertEqual(restored["results"][0]["html"]["reused"], "previous_diagnostics")
        self.assertFalse(restored["results"][0]["html"]["local_file_available"])

    def test_old_unverified_diagnostics_must_be_fetched_again(self):
        baseline, _ = self.run_fetch([Response(html(version=None))])
        old_html = baseline["results"][0]["html"]
        old_html.pop("diagnostics_version")
        old_html.update(needs_pdf=True, fallback_scope="full_document", needs_pdf_l2=True)
        with_new_rule, session = self.run_fetch([Response(html())], previous_results=baseline["results"])
        self.assertEqual([call[0] for call in session.calls], [ROBOTS, HTML_URL])
        self.assertIsNone(old_html["returned_version"])
        self.assertTrue(with_new_rule["results"][0]["html"]["attempted_this_run"])
        self.assertEqual(with_new_rule["results"][0]["html"]["returned_version"], 2)

    def test_unknown_version_makes_no_network_request(self):
        report, session = self.run_fetch([], [{**PAPER, "version": None}], include_policy=False)
        self.assertEqual(session.calls, [])
        self.assertEqual(report["results"][0]["status"], "version_unresolved")

    def test_404_and_200_without_body_are_distinct(self):
        report, _ = self.run_fetch([Response(code=404), Response(b"<html><p>Not the paper</p></html>")], [PAPER, OTHER])
        self.assertEqual([row["status"] for row in report["results"]], ["not_available", "invalid_content"])
        self.assertEqual(summarize_acquisition(report["results"])["html_availability_rate"], 0)
        self.assertTrue(all(row["needs_pdf"] for row in report["results"]))

    def test_partial_conversion_keeps_structure_and_needs_pdf(self):
        report, _ = self.run_fetch([Response(html(details='<div class="ltx_ERROR">failure</div>'))])
        row = report["results"][0]
        self.assertEqual(row["status"], "partial")
        self.assertEqual(row["html"]["structure"]["conversion_error_nodes"], 1)
        self.assertTrue(row["needs_pdf"])
        self.assertEqual(summarize_acquisition(report["results"])["html_with_conversion_issues"], 1)

    def test_invalid_pdf_does_not_confirm_fallback(self):
        report, session = self.run_fetch([Response(code=404), Response(b"%PDF-1.4\nbad pdf", mime="application/pdf")],
                                         mode="pdf-fallback")
        self.assertEqual([call[0] for call in session.calls], [ROBOTS, HTML_URL, PDF_URL])
        row = report["results"][0]
        self.assertEqual(row["pdf"]["status"], "invalid_content")
        self.assertEqual(row["state"], "acquisition_failed")
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_pdf_reuses_negative_html_diagnostic_without_repeating_html(self):
        first, _ = self.run_fetch([Response(code=404)])
        self.cache = self.root / "later-cache"
        second, session = self.run_fetch([
            Response(PDF_WITH_ID, mime="application/pdf"),
        ], mode="pdf-fallback", previous_results=first["results"])
        self.assertEqual([call[0] for call in session.calls], [ROBOTS, PDF_URL])
        self.assertEqual(second["results"][0]["html"]["reused"], "previous_diagnostics")
        self.assertEqual(second["results"][0]["state"], "acquired")

    def test_pdf_reuses_mismatched_html_diagnostic_and_records_archive_license(self):
        target = {**PAPER, "license": "https://creativecommons.org/licenses/by/4.0/"}
        first, _ = self.run_fetch([Response(html(version=1))], targets=[target])
        self.assertEqual(first["results"][0]["html"]["status"], "version_mismatch")
        self.cache = self.root / "later-cache"
        second, session = self.run_fetch([
            Response(PDF_WITH_ID, mime="application/pdf"),
        ], targets=[target], mode="pdf-fallback", previous_results=first["results"])
        self.assertEqual([call[0] for call in session.calls], [ROBOTS, PDF_URL])
        result = second["results"][0]
        self.assertEqual(result["html"]["reused"], "previous_diagnostics")
        self.assertEqual(result["pdf"]["license_source"], "pinned_arxiv_archive")

    def test_unverified_identity_without_conflict_requires_review_instead_of_pdf(self):
        report, session = self.run_fetch([Response(html(version=None))], mode="pdf-fallback")
        self.assertEqual([call[0] for call in session.calls], [ROBOTS, HTML_URL])
        self.assertIsNone(report["results"][0]["pdf"])

    def test_redirects_cannot_change_domain_path_or_version(self):
        values = (
            ("https://outside.example/file?token=secret", "access_denied"),
            ("/html/2612.10001", "version_unverified"),
            ("/html/2612.10001v3", "version_mismatch"),
            ("/html/2612.10002v2", "version_mismatch"),
            ("/abs/2612.10001v2", "not_available"),
        )
        for url, expected in values:
            with self.subTest(location=url):
                report, session = self.run_fetch([Response(code=302, headers={"Location": url})])
                self.assertEqual(len(session.calls), 2)
                self.assertEqual(report["results"][0]["status"], expected)
                self.assertIsNone(report["results"][0]["html"]["returned_version"])
                self.assertNotIn("secret", json.dumps(report))

    def test_safe_redirect_counts_a_request_and_honors_interval(self):
        report, session = self.run_fetch([
            Response(code=404), Response(code=301, headers={"Location": "/pdf/2612.10001v2.pdf"}),
            Response(PDF_WITH_ID, mime="application/pdf"),
        ], mode="pdf-fallback")
        self.assertEqual(report["budget"]["http_requests"], 4)
        self.assertEqual([time for _, time, _ in session.calls], [100, 115, 130, 145])

    def test_robots_disallow_and_stricter_delay(self):
        blocked, session = self.run_fetch([
            Response(b"User-agent: *\nDisallow: /html\n", mime="text/plain"),
        ], include_policy=False)
        self.assertEqual(blocked["results"][0]["status"], "access_denied")
        self.assertEqual(len(session.calls), 1)
        strict, session = self.run_fetch([
            Response(b"User-agent: *\nCrawl-delay: 22.5\nAllow: /html\n", mime="text/plain"),
            Response(html()),
        ], include_policy=False)
        self.assertEqual(strict["results"][0]["status"], "available")
        self.assertEqual(session.calls[1][1] - session.calls[0][1], 22.5)

    def test_retry_after_backoff_and_limits_stop_without_switching_host(self):
        report, session = self.run_fetch([
            Response(code=503, headers={"Retry-After": "45"}),
            Response(code=429, headers={"Retry-After": "60"}),
        ], [PAPER, OTHER])
        self.assertEqual([call[1] for call in session.calls], [100, 115, 160])
        self.assertEqual(report["budget"]["retries"], 1)
        self.assertEqual([row["status"] for row in report["results"]], ["rate_limited", "budget_skipped"])
        self.assertEqual(report["results"][0]["html"]["retry_after_seconds"], 60)
        self.assertEqual(report["budget"]["stop_reason"], "http_429")
        again, session = self.run_fetch([Response(html())])
        self.assertEqual(session.calls[0][1], 220)
        self.assertEqual(again["results"][0]["status"], "available")

    def test_repeated_transport_failures_stop_the_batch(self):
        report, session = self.run_fetch([Timeout(), Timeout(), Timeout()], [PAPER, OTHER], mode="pdf-fallback")
        self.assertEqual(len(session.calls), 4)
        self.assertEqual(report["budget"]["stop_reason"], "consecutive_transport_failures")
        self.assertEqual(report["results"][0]["status"], "timeout")
        self.assertFalse(report["results"][0]["needs_pdf"])

    def test_request_paper_and_time_budgets_preserve_completed_rows(self):
        request, _ = self.run_fetch([Response(html())], [PAPER, OTHER], config=FetchConfig(max_requests=2))
        self.assertEqual(request["budget"]["exhausted"], "request")
        self.assertEqual([row["state"] for row in request["results"]], ["acquired", "planned"])
        paper_limit, _ = self.run_fetch([], [PAPER, OTHER], include_policy=False, config=FetchConfig(max_papers=1))
        self.assertEqual(paper_limit["budget"]["exhausted"], "paper")
        self.assertEqual(paper_limit["results"][1]["status"], "budget_skipped")
        self.clock.sleep(20)
        time_limit, _ = self.run_fetch([], [OTHER], config=FetchConfig(max_runtime_seconds=5))
        self.assertEqual(time_limit["budget"]["exhausted"], "time")
        self.assertEqual(time_limit["budget"]["http_requests"], 1)

    def test_stream_file_and_total_budget_count_actual_bytes(self):
        file_limit, _ = self.run_fetch([Response(html())], config=FetchConfig(html_max_bytes=60))
        self.assertEqual(file_limit["results"][0]["status"], "size_limit")
        self.assertEqual(file_limit["budget"]["downloaded_bytes"], len(POLICY) + 60)
        total_limit, _ = self.run_fetch([Response(html())], config=FetchConfig(max_total_bytes=len(POLICY) + 30))
        self.assertEqual(total_limit["budget"]["exhausted"], "byte")
        self.assertEqual(total_limit["budget"]["downloaded_bytes"], len(POLICY) + 30)
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_interrupted_and_truncated_download_are_never_success(self):
        for reply in (Response(reader=InterruptedRead()), Response(b"tiny", headers={"Content-Length": "10"})):
            with self.subTest(reply=reply):
                report, _ = self.run_fetch([reply], config=FetchConfig(max_retries=0))
                self.assertEqual(report["results"][0]["status"], "network_error")
                self.assertEqual(list(self.cache.iterdir()), [])

    def test_resume_diagnostics_makes_zero_requests_and_reports_both_denominators(self):
        first, _ = self.run_fetch([Response(html())])
        self.cache = self.root / "later-cache"
        report, session = self.run_fetch([], include_policy=False, previous_results=first["results"])
        self.assertEqual(session.calls, [])
        summary = summarize_acquisition(report["results"])
        self.assertIsNone(summary["html_availability_rate"])
        self.assertEqual(summary["fixed_sample_html_body_coverage"], 1)
        self.assertFalse(report["results"][0]["html"]["local_file_available"])

    def test_require_local_html_refetches_diagnostics_then_reuses_verified_private_bytes(self):
        first, _ = self.run_fetch([Response(html())])
        original, = first["results"]
        self.cache = self.root / "new-job-cache"
        second, session = self.run_fetch([Response(html())], require_local_body=True, previous_results=[original])
        self.assertEqual([call[0] for call in session.calls], [ROBOTS, HTML_URL])
        document = second["results"][0]["html"]
        self.assertTrue(document["local_file_available"])
        self.assertEqual(read_local_html(self.cache, PAPER, document), html())
        third, cached = self.run_fetch([], include_policy=False, require_local_body=True)
        self.assertEqual(cached.calls, [])
        self.assertEqual(third["results"][0]["html"]["reused"], "cache")
        (next(self.cache.glob("*.html"))).write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            read_local_html(self.cache, PAPER, document)
        with self.assertRaisesRegex(ValueError, "verified local HTML"):
            read_local_html(self.cache, OTHER, document)
