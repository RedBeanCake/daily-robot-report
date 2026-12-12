import hashlib
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import fulltext_experiment_inputs as inputs


def diagnostic_zip(*, run_id="99-2", code_sha="a" * 40, alter=None, raw_file=None, parse=False):
    schemas = {**inputs.OUTPUT_SCHEMAS, **(inputs.OPTIONAL_OUTPUT_SCHEMAS if parse else {})}
    documents = {
        filename: json.dumps({"schema_version": schema, "run_id": run_id, "provenance": inputs.fixed_provenance()}).encode()
        for filename, schema in schemas.items()
    }
    documents["manifest.json"] = json.dumps({
        "schema_version": inputs.EXPERIMENT_SCHEMA, "run_id": run_id, "code_sha": code_sha,
        "files": {filename: hashlib.sha256(content).hexdigest() for filename, content in documents.items()},
    }).encode()
    if alter:
        documents[alter] = b"{}"
    if raw_file:
        documents[raw_file] = b"paper source must never be restored as diagnostics"
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for filename, content in documents.items():
            archive.writestr(filename, content)
    buffer.seek(0)
    return buffer


def workflow_run(path=inputs.WORKFLOW, repository=inputs.REPOSITORY):
    return {"id": 99, "path": path, "event": "workflow_dispatch", "status": "completed", "run_attempt": 2,
            "repository": {"full_name": repository, "id": 5}, "head_repository": {"full_name": repository},
            "head_sha": "a" * 40}


class FulltextInputTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_stages_local_pinned_inputs_without_network(self):
        input_filter, input_signals = self.root / "filter.zip", self.root / "signals.zip"
        input_filter.write_bytes(b"H2")
        input_signals.write_bytes(b"S4-B")
        output = self.root / "inputs"

        def archive(commit, destination):
            self.assertEqual(commit, inputs.ARCHIVE_REF)
            destination.mkdir()
            (destination / "2026-12-08.json").write_text("{}")

        with patch.object(inputs, "FILTER_SHA256", hashlib.sha256(b"H2").hexdigest()), patch.object(
                inputs, "SIGNALS_SHA256", hashlib.sha256(b"S4-B").hexdigest()), patch.object(
                inputs, "extract_archive", side_effect=archive), patch.object(inputs, "github_json") as api:
            inputs.prepare(output, inputs.REPOSITORY, filter_zip=input_filter, signals_zip=input_signals)
        api.assert_not_called()
        self.assertEqual((output / "h2.zip").read_bytes(), b"H2")
        self.assertEqual((output / "s4-b.zip").read_bytes(), b"S4-B")
        self.assertTrue((output / "archives" / "2026-12-08.json").is_file())
        self.assertEqual(input_filter.read_bytes(), b"H2")
        self.assertEqual(input_signals.read_bytes(), b"S4-B")

    def test_rejects_invalid_input_hash_before_staging(self):
        corrupted = self.root / "bad.zip"
        corrupted.write_bytes(b"not the fixed H2 ZIP")
        output = self.root / "inputs"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            inputs.prepare(output, inputs.REPOSITORY, filter_zip=corrupted, signals_zip=corrupted)
        self.assertFalse(output.exists())

    def test_restores_only_expected_verified_diagnostics(self):
        output = self.root / "restored"
        inputs.restore_diagnostics(diagnostic_zip(), output, "99-2", "a" * 40)
        self.assertEqual({item.name for item in output.iterdir()}, set(inputs.OUTPUT_NAMES))
        for filename, schema in inputs.OUTPUT_SCHEMAS.items():
            self.assertEqual(json.loads((output / filename).read_text())["schema_version"], schema)

    def test_rejects_tampered_or_extra_files_and_wrong_code_sha(self):
        cases = ((diagnostic_zip(alter="acquisition_state.json"), "a" * 40, "SHA-256"),
                 (diagnostic_zip(raw_file="cached-paper.html"), "a" * 40, "Unexpected files"),
                 (diagnostic_zip(raw_file="paper.md", parse=True), "a" * 40, "Unexpected files"),
                 (diagnostic_zip(raw_file="paper_document.json", parse=True), "a" * 40, "Unexpected files"),
                 (diagnostic_zip(alter="parse_summary.json", parse=True), "a" * 40, "SHA-256"),
                 (diagnostic_zip(raw_file="../private.pdf"), "a" * 40, "Unexpected files"),
                 (diagnostic_zip(), "c" * 40, "run, code or expected"))
        output = self.root / "restored"
        for archive, code_sha, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                inputs.restore_diagnostics(archive, output, "99-2", code_sha)
            self.assertFalse(output.exists())

    def test_restores_optional_summary_without_private_document(self):
        output = self.root / "parsed"
        inputs.restore_diagnostics(diagnostic_zip(parse=True), output, "99-2", "a" * 40)
        self.assertEqual({item.name for item in output.iterdir()}, {*inputs.OUTPUT_NAMES, "parse_summary.json"})

    def test_resume_checks_same_repo_expected_workflow_run_and_api_digest(self):
        run = workflow_run()
        data = diagnostic_zip().getvalue()
        metadata = {"id": 44, "name": "paper-fulltext-acquisition-99-2", "expired": False}
        verified = {**metadata, "size_in_bytes": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                    "workflow_run": {"id": 99, "repository_id": 5, "head_repository_id": 5, "head_sha": "a" * 40}}

        def download(command, **kwargs):
            self.assertEqual(command, ["gh", "api", f"repos/{inputs.REPOSITORY}/actions/artifacts/44/zip"])
            kwargs["stdout"].write(data)

        output = self.root / "restored"
        with patch.object(inputs, "github_json", side_effect=[run, {"artifacts": [metadata]}, verified]) as api, patch.object(
                inputs.subprocess, "run", side_effect=download):
            inputs.restore_run(inputs.REPOSITORY, "99", output, self.root)
        self.assertEqual(api.call_count, 3)
        self.assertTrue((output / "acquisition_state.json").is_file())

        for foreign in (workflow_run(path=".github/workflows/wrong.yml"), workflow_run(repository="other/project")):
            with patch.object(inputs, "github_json", return_value=foreign):
                with self.assertRaisesRegex(ValueError, "expected repository and workflow"):
                    inputs.restore_run(inputs.REPOSITORY, "99", self.root / "invalid", self.root)

    def test_preflight_blocks_another_active_arxiv_workflow(self):
        with patch.object(inputs, "github_json", side_effect=[{"workflow_runs": []}, {"workflow_runs": [{"id": 1}]}]) as api:
            with self.assertRaisesRegex(ValueError, "queued.*daily.yml"):
                inputs.check_arxiv_workflows(inputs.REPOSITORY)
        self.assertEqual(api.call_count, 2)

    def test_artifact_upload_has_exact_metadata_allowlist_and_private_cache_is_separate(self):
        workflow = Path(__file__).resolve().parents[1] / inputs.WORKFLOW
        source = workflow.read_text()
        self.assertIn("--cache-dir \"$EXPERIMENT_DIR/private-cache\"", source)
        allowlist = source.split("          path: |\n", 1)[1].split("          if-no-files-found:", 1)[0]
        self.assertEqual({line.strip() for line in allowlist.splitlines() if line.strip()}, {
            "${{ runner.temp }}/paper-fulltext-experiment/result/" + filename
            for filename in (*inputs.OUTPUT_NAMES, *inputs.OPTIONAL_OUTPUT_SCHEMAS)
        })


if __name__ == "__main__":
    unittest.main()
