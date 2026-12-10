"""Prepare a pinned archive and a verified, explicitly selected Actions state."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryFile
from zipfile import BadZipFile, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paper_signal_history import COMMIT, DAY_FILE, FILES, SCHEMA, STATE_LIMIT, load_state, sha

WORKFLOW = ".github/workflows/signals-refresh-experiment.yml"
RUN_ID = re.compile(r"[1-9][0-9]{0,19}")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
MANIFEST = "manifest.json"


def extract_archive(ref, destination):
    if not COMMIT.fullmatch(ref):
        raise ValueError("archive_ref must be a full commit SHA")
    resolved = subprocess.check_output(["git", "rev-parse", "--verify", ref + "^{commit}"], text=True).strip()
    if resolved != ref.lower():
        raise ValueError("archive_ref did not resolve to the supplied commit")
    prefix = "data/arxiv/"
    tree = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", ref, "--", prefix], text=True)
    destination.mkdir()
    for path in tree.splitlines():
        filename = path.removeprefix(prefix)
        if DAY_FILE.fullmatch(filename):
            (destination / filename).write_bytes(subprocess.check_output(["git", "show", f"{ref}:{path}"]))


def unpack_artifact(source, destination, expected_run_id):
    with ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) != 3 or {item.filename for item in members} != {*FILES, MANIFEST}:
            raise ValueError("Artifact must contain exactly the expected state files")
        if sum(entry.file_size for entry in members) > STATE_LIMIT:
            raise ValueError("Artifact is too large")
        manifest = json.loads(archive.read(MANIFEST))
        if (manifest["schema_version"] != SCHEMA or manifest["run_id"] != expected_run_id
                or set(manifest["files"]) != set(FILES)):
            raise ValueError("Artifact schema or run identity mismatch")
        destination.mkdir()
        for name in FILES:
            content = archive.read(name)
            if sha(content) != manifest["files"][name]:
                raise ValueError(f"Artifact checksum mismatch for {name}")
            (destination / name).write_bytes(content)
        state = load_state(destination / FILES[0])
        summary = json.loads((destination / FILES[1]).read_bytes())
        if (state["last_run_id"] != expected_run_id or summary["run_id"] != expected_run_id
                or summary["schema_version"] != SCHEMA
                or state["runs"][expected_run_id]["code_sha"] != summary["code_sha"]):
            raise ValueError("State, summary and manifest refer to different runs")
        return destination / FILES[0]


def github_json(path):
    return json.loads(subprocess.check_output(["gh", "api", path], stderr=subprocess.DEVNULL))


def restore_run(repository, run_id, destination):
    if not REPOSITORY.fullmatch(repository) or not RUN_ID.fullmatch(run_id):
        raise ValueError("Invalid repository or previous_run_id")
    endpoint = f"repos/{repository}/actions/runs/{run_id}"
    run = github_json(endpoint)
    if (str(run["id"]) != run_id or run["path"].split("@", 1)[0] != WORKFLOW
            or run["event"] != "workflow_dispatch" or run["status"] != "completed"
            or run["head_repository"]["full_name"].lower() != repository.lower()
            or run["repository"]["full_name"].lower() != repository.lower()
            or type(run["run_attempt"]) is not int or run["run_attempt"] < 1):
        raise ValueError("Selected run is not a completed manual refresh from this repository")
    identity = f"{run_id}-{run['run_attempt']}"
    listing = github_json(endpoint + "/artifacts?per_page=100")
    matches = [a for a in listing["artifacts"] if a["name"] == f"paper-signals-state-{identity}" and not a["expired"]]
    if len(matches) != 1 or type(matches[0]["id"]) is not int or not 0 < matches[0]["size_in_bytes"] <= STATE_LIMIT:
        raise ValueError("No unique, available state Artifact for the selected run attempt")
    artifact = matches[0]
    # Select the endpoint ourselves. Provider-supplied download URLs are not used.
    with TemporaryFile() as downloaded:
        subprocess.run(["gh", "api", f"repos/{repository}/actions/artifacts/{artifact['id']}/zip"],
                       check=True, stdout=downloaded, stderr=subprocess.DEVNULL)
        if downloaded.tell() > STATE_LIMIT:
            raise ValueError("Artifact download is too large")
        state_file = unpack_artifact(downloaded, destination, identity)
    state = load_state(state_file)
    if state["runs"][identity]["code_sha"] != run["head_sha"]:
        raise ValueError("Artifact code SHA differs from the selected Actions run")
    return state_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-ref", required=True)
    parser.add_argument("--archive-dir", required=True, type=Path)
    parser.add_argument("--previous-run-id", default="")
    parser.add_argument("--repository", required=True)
    parser.add_argument("--previous-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.previous_run_id:
            restore_run(args.repository, args.previous_run_id, args.previous_dir)
        extract_archive(args.archive_ref, args.archive_dir)
    except (BadZipFile, OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
