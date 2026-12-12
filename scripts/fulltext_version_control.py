"""Plan or manually run a two-version official HTML control for arXiv:2612.05650."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

from bs4 import BeautifulSoup

from paper_fulltext_fetch import BASE, FetchConfig, accepted_document, acquire, cache_paths
from paper_fulltext_structure import body_paragraphs, paper_container, visible_text

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_REF = "5180c58388d51911c88235260a562aba0b3f4c6e"
PAPER_ID = "2612.05650"
ARCHIVES = {
    1: ("2026-12-04", "da9721820afc2887f61ec05022cc509ea802950d1b8b67fc162f9841783a65b1"),
    2: ("2026-12-11", "83b442f6bce62a85ea536f2ed17bfd8ef4a049fae639bdc81b89487f02b13974"),
}
CONFIG = FetchConfig(max_papers=2, max_requests=5, max_retries=0, max_runtime_seconds=240)


def pinned_versions():
    targets, history = [], []
    for version, (day, fingerprint) in ARCHIVES.items():
        archive = subprocess.check_output(["git", "show", f"{ARCHIVE_REF}:data/arxiv/{day}.json"], cwd=ROOT)
        if sha256(archive).hexdigest() != fingerprint:
            raise ValueError(f"Control archive does not match its SHA-256 for {day}")
        matches = [row for row in json.loads(archive)["papers"]
                   if row["id"] == PAPER_ID and row["version"] == version]
        if len(matches) != 1:
            raise ValueError(f"Expected one pinned control entry for version {version}")
        row = matches[0]
        identifier = f"{PAPER_ID}v{version}"
        targets.append({"id": PAPER_ID, "version": version, "title": row["title"], "expected_abstract": row["abstract"]})
        history.append({"version": version, "archive_date": day, "archive_sha256": fingerprint,
                        "archive_sources": row["sources"], "archive_title": row["title"],
                        "archive_abstract_sha256": sha256(row["abstract"].encode()).hexdigest(),
                        "official_version_history_url": f"{BASE}/abs/{identifier}#submission-history",
                        "requested_url": f"{BASE}/html/{identifier}"})
    return targets, history


def body_probe(document, cache):
    if (not accepted_document(document) or document.get("local_file_available") is not True
            or document.get("quality_grade") not in {"Q2", "Q3"}):
        return None
    path, _ = cache_paths(cache, document["requested_id"], "html")
    with path.open("rb") as handle:
        data = handle.read(CONFIG.html_max_bytes + 1)
    if len(data) > CONFIG.html_max_bytes or sha256(data).hexdigest() != document["sha256"]:
        return None
    paper = paper_container(BeautifulSoup(data, "html.parser"))
    if paper is None:
        return None
    return {"body_text_sha256": document["structure"]["body_text_sha256"],
            "aloha_in_body_paragraphs": any(re.search(r"\bALOHA\b", visible_text(node), re.I)
                                           for node in body_paragraphs(paper))}


def compare_bodies(old, new):
    if not old or not new or not old.get("body_text_sha256") or not new.get("body_text_sha256"):
        return "inconclusive_missing_verified_body"
    if old["body_text_sha256"] == new["body_text_sha256"]:
        return "same_normalized_body_text"
    if old["aloha_in_body_paragraphs"] is False and new["aloha_in_body_paragraphs"] is True:
        return "expected_aloha_body_difference_observed"
    return "different_normalized_body_text_expected_difference_unconfirmed"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Authorize the manual two-document HTML run")
    parser.add_argument("--cache-dir", type=Path, help="Private storage outside the repository")
    parser.add_argument("--output", type=Path, required=True, help="New metadata-only JSON file outside the repository")
    args = parser.parse_args(argv)
    try:
        output = args.output.resolve()
        cache = args.cache_dir.resolve() if args.cache_dir else None
        if output.exists() or output.is_relative_to(ROOT) or (cache and output.is_relative_to(cache)):
            raise ValueError("Output must be a new file outside the repository and private cache")
        if args.fetch and cache is None:
            raise ValueError("--fetch requires --cache-dir")
        targets, history = pinned_versions()
        report = {"schema_version": "arxiv-html-version-control-v1", "id": PAPER_ID, "archive_ref": ARCHIVE_REF,
                  "version_history": history, "comparison": "not_run"}
        if args.fetch:
            outcome = acquire(targets, cache_dir=cache, config=CONFIG)
            documents = [row["html"] for row in outcome["results"]]
            probes = [body_probe(document, cache) for document in documents]
            report.update(config=outcome["config"], budget=outcome["budget"], documents=documents,
                          body_probes=probes, comparison=compare_bodies(*probes))
        with output.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
