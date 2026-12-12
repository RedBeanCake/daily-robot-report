"""Prepare pinned F1 inputs and restore diagnostics from a verified Actions artifact."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from scripts.signals_refresh_inputs import extract_archive, github_json


REPOSITORY = "RedBeanCake/daily-robot-report"
WORKFLOW = ".github/workflows/fulltext-acquisition-experiment.yml"
ARCHIVE_REF = "2c54f2eb3c0c57fd8f0669fb5d8330e3a873e000"
ANALYSIS_DATE = "2026-12-08"
EVALUATION_AT = "2026-12-10T07:19:18.385849+00:00"
FILTER_SHA256 = "c0f7ed5ada03360234bc94523dc90a778a77f6032f0d74bbe1de86179f60923d"
SIGNALS_SHA256 = "4c5d76f42c9c049ac26de435fc18ffebd58573ceeaffe09830338814642de381"
EXPERIMENT_SCHEMA = "paper-fulltext-acquisition-experiment-v1"
OUTPUT_SCHEMAS = {
    "analysis_plan.json": "paper-analysis-plan-v1",
    "acquisition_state.json": "paper-analysis-state-v1",
    "acquisition_summary.json": EXPERIMENT_SCHEMA,
}
OUTPUT_NAMES = (*OUTPUT_SCHEMAS, "manifest.json")
PARSE_SUMMARY_SCHEMA = "paper-fulltext-parse-summary-v1"
OPTIONAL_OUTPUT_SCHEMAS = {"parse_summary.json": PARSE_SUMMARY_SCHEMA}
ARTIFACT_LIMIT = 64 * 1024 * 1024
RUN_ID_PATTERN = re.compile(r"[1-9][0-9]{0,18}")
SHA_PATTERN = re.compile(r"[0-9a-f]{64}")


def fixed_provenance():
    return {"archive_ref": ARCHIVE_REF, "filter_sha256": FILTER_SHA256, "signals_sha256": SIGNALS_SHA256}


def verify_repository(repository):
    if repository.casefold() != REPOSITORY.casefold():
        raise ValueError("F1 artifacts must come from RedBeanCake/daily-robot-report")


def checked_run(repository, run_id, workflow, *, attempt=None):
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError("Expected a numeric GitHub Actions run ID")
    endpoint = f"repos/{repository}/actions/runs/{run_id}"
    run = github_json(f"{endpoint}/attempts/{attempt}" if attempt is not None else endpoint)
    if (str(run["id"]) != run_id or run["path"].split("@", 1)[0] != workflow
            or run["event"] != "workflow_dispatch" or run["status"] != "completed"
            or run["repository"]["full_name"].casefold() != repository.casefold()
            or run["head_repository"]["full_name"].casefold() != repository.casefold()
            or type(run["run_attempt"]) is not int or run["run_attempt"] < 1
            or (attempt is not None and run["run_attempt"] != attempt)):
        raise ValueError("Run is not a completed manual run of the expected repository and workflow")
    return run


def verify_file(path, expected_sha):
    if not 0 < path.stat().st_size <= ARTIFACT_LIMIT:
        raise ValueError("Artifact size exceeds the configured bounds")
    with path.open("rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    if digest != expected_sha:
        raise ValueError(f"Artifact SHA-256 mismatch for {path.name}")


def download_artifact(repository, artifact_id, name, run, destination, *, expected_sha=None):
    endpoint = f"repos/{repository}/actions/artifacts/{artifact_id}"
    artifact = github_json(endpoint)
    origin = artifact["workflow_run"]
    digest = artifact["digest"].removeprefix("sha256:")
    expected_repo_id = run["repository"]["id"]
    if (artifact["id"] != artifact_id or artifact["name"] != name or artifact["expired"] is not False
            or type(artifact["size_in_bytes"]) is not int or not 0 < artifact["size_in_bytes"] <= ARTIFACT_LIMIT
            or origin["id"] != run["id"] or origin["repository_id"] != expected_repo_id
            or origin["head_repository_id"] != expected_repo_id
            or origin["head_sha"] != run["head_sha"]
            or not SHA_PATTERN.fullmatch(digest) or (expected_sha is not None and digest != expected_sha)):
        raise ValueError(f"GitHub Artifact provenance, size or digest check failed for {name}")
    # Discard gh stderr which might include a temporary signed download URL.
    with destination.open("xb") as handle:
        subprocess.run(["gh", "api", f"{endpoint}/zip"], check=True, timeout=120,
                       stdout=handle, stderr=subprocess.DEVNULL)
    verify_file(destination, digest)


def fetch_pinned_inputs(repository, destination):
    specs = (
        ("48316615906", ".github/workflows/filter-experiment.yml", 16292200872,
         "paper-filter-ratings-48316615906-1", "h2.zip", FILTER_SHA256),
        ("48494535804", ".github/workflows/signals-refresh-experiment.yml", 16376546258,
         "paper-signals-state-48494535804-1", "s4-b.zip", SIGNALS_SHA256),
    )
    for run_id, workflow, artifact_id, name, filename, sha in specs:
        run = checked_run(repository, run_id, workflow, attempt=1)
        if run["conclusion"] != "success":
            raise ValueError("Pinned F1 input did not complete successfully")
        download_artifact(repository, artifact_id, name, run, destination / filename, expected_sha=sha)


def restore_diagnostics(source, destination, run_identity, code_sha):
    """Accept only the four public JSON files with matching hashes and F1 provenance."""
    with ZipFile(source) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if (len(names) != len(entries) or not set(OUTPUT_NAMES) <= names
                or names - set(OUTPUT_NAMES) - OPTIONAL_OUTPUT_SCHEMAS.keys()
                or sum(entry.file_size for entry in entries) > ARTIFACT_LIMIT):
            raise ValueError("Unexpected files or excessive size in fulltext diagnostics Artifact")
        contents = {filename: archive.read(filename) for filename in sorted(names)}
    schemas = {**OUTPUT_SCHEMAS, **{name: schema for name, schema in OPTIONAL_OUTPUT_SCHEMAS.items() if name in names}}
    manifest = json.loads(contents["manifest.json"])
    if (manifest["schema_version"] != EXPERIMENT_SCHEMA or manifest["run_id"] != run_identity
            or manifest["code_sha"] != code_sha or set(manifest["files"]) != set(schemas)):
        raise ValueError("Diagnostics manifest does not match this run, code or expected filenames")
    provenance = fixed_provenance()
    for filename, schema in schemas.items():
        data = contents[filename]
        if sha256(data).hexdigest() != manifest["files"][filename]:
            raise ValueError(f"Diagnostics SHA-256 mismatch for {filename}")
        payload = json.loads(data)
        if (payload["schema_version"] != schema
                or any(payload["provenance"].get(key) != value for key, value in provenance.items())):
            raise ValueError(f"Diagnostics schema or pinned F1 provenance mismatch for {filename}")
        if filename in {"acquisition_summary.json", "parse_summary.json"} and payload["run_id"] != run_identity:
            raise ValueError("Diagnostics summary does not match the selected run")
    destination.mkdir()
    for filename, data in contents.items():
        (destination / filename).write_bytes(data)


def restore_run(repository, run_id, destination, scratch):
    run = checked_run(repository, run_id, WORKFLOW)
    identity = f"{run_id}-{run['run_attempt']}"
    name = f"paper-fulltext-acquisition-{identity}"
    listing = github_json(f"repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100")
    matching = [item for item in listing["artifacts"] if item["name"] == name and item["expired"] is False]
    if len(matching) != 1 or type(matching[0]["id"]) is not int:
        raise ValueError("No unique fulltext diagnostics Artifact for that run attempt")
    previous = scratch / "previous.zip"
    download_artifact(repository, matching[0]["id"], name, run, previous)
    restore_diagnostics(previous, destination, identity, run["head_sha"])


def prepare(output, repository, previous_run_id="", filter_zip=None, signals_zip=None):
    verify_repository(repository)
    if output.exists() or output.is_symlink():
        raise ValueError("Input staging directory must be new")
    if (filter_zip is None) != (signals_zip is None):
        raise ValueError("Supply both pinned local ZIP files or neither")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        scratch = Path(temp)
        staged = scratch / "inputs"
        staged.mkdir(mode=0o700)
        if filter_zip is None:
            fetch_pinned_inputs(repository, staged)
        else:
            for path, filename, digest in ((filter_zip, "h2.zip", FILTER_SHA256),
                                           (signals_zip, "s4-b.zip", SIGNALS_SHA256)):
                verify_file(path, digest)
                shutil.copyfile(path, staged / filename)
                verify_file(staged / filename, digest)
        extract_archive(ARCHIVE_REF, staged / "archives")
        if previous_run_id:
            restore_run(repository, previous_run_id, staged / "previous", scratch)
        staged.rename(output)


def check_arxiv_workflows(repository):
    """Preflight existing workflows that can issue arXiv requests."""
    verify_repository(repository)
    for filename in ("daily.yml", "signals-experiment.yml", "signals-refresh-experiment.yml"):
        for status in ("in_progress", "queued"):
            endpoint = f"repos/{repository}/actions/workflows/{filename}/runs?status={status}&per_page=1"
            if github_json(endpoint)["workflow_runs"]:
                raise ValueError(f"Wait for the {status} arXiv-capable workflow before acquiring text: {filename}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    staging = commands.add_parser("prepare", help="stage pinned H2, S4-B and archive inputs")
    staging.add_argument("--output-dir", type=Path, required=True)
    staging.add_argument("--previous-run-id", default="")
    staging.add_argument("--filter-zip", type=Path)
    staging.add_argument("--signals-zip", type=Path)
    guard = commands.add_parser("guard", help="check other arXiv-capable Actions")
    for subparser in (staging, guard):
        subparser.add_argument("--repository", default=REPOSITORY)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            prepare(args.output_dir, args.repository, args.previous_run_id, args.filter_zip, args.signals_zip)
        else:
            check_arxiv_workflows(args.repository)
    except (BadZipFile, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
