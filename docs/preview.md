# Ohana Research Preview

The public reader lives at [preview/](https://redbeancake.github.io/daily-robot-report/preview/).
Daily and library data stay in the parent site. The reader loads the public index and day shards on open. Reload an old tab to see a new edition. Reports and plates load on demand. No service worker. Bookmarks and preferences use the preview path. The browser may read the parent theme selection on first visit. Import and export cover local reading marks only.

## Release

1. Review the public inputs in `preview/` and the three public shell files. The release contains the reviewed reader, static map data and allowlisted supporting assets. In particular, the 20 full academic surveys are static same-origin HTML at `preview/surveys/<slug>.html`; the Survey tab directly embeds each reviewed document without displaying the older concise overview. The full-screen link, cross-direction editorial articles, Explore, Insights and Weekly remain available. The iframe prohibits scripts and uses the same-origin static approved article. Keep sources and citations in the reviewed data. No original PDFs or image bundles. Keep experimental results out of this tree.
2. For a new topic add its slug, label, English name, question, match expression and relevant board names in topics.json. Each landscape or weekly section has a heading, prose and versioned references. Add new issue IDs without overwriting previous editions. A publication count describes index coverage. Route changes and revisions of previous interpretations require editorial review.
3. Review the diff before updating the corresponding SHA-256 entries in `scripts/preview-review.json`. Run `python3 scripts/build_preview.py NEW_EMPTY_PATH` with Node available. Any mismatched shell or content input stops the build. Inspect all built assets as public Internet content. Static input hashes detect drift but do not establish publishing rights.
4. For a local check, extract a clean gh-pages tree excluding preview into a temporary site, build into its preview subfolder, then run `python3 tests/preview_reader.py SITE` with Playwright and Chrome. The reader check visits all 20 deep surveys at desktop and mobile widths, follows their internal and return links, and verifies output hashes. Run `python3 tests/preview_publish.py SITE` to simulate publication against a disposable bare repository.
5. Merging reviewed preview inputs into main starts **Publish Preview**. For a manual update run it from main with restore blank. The read-only job checks the build against current Pages data. Only the second job writes Pages. It rebuilds from the pinned commit without using artifacts from untrusted jobs. Check the Pages build and both live URLs afterwards. A push changing only scripts requires manual dispatch. No Pages write is triggered by pull requests.

## Isolation and recovery

The four existing public static publish steps replace the production tree including deletions, carrying only the existing preview tree ID. They never import the preview builder or require a preview artifact. Preview publication does the inverse. Both create a child of the observed Pages tip and push without force. A conflicting update triggers a fresh read, with retries only if the owned side has not changed. The preview queue is separate from the daily queue. No production deployment runs for an ordinary preview release.

To roll back, find a prior `preview: ` commit in the latest 100 commits on gh-pages and pass its full SHA as restore to **Publish Preview** on main. This writes only the old preview subtree over the current production root. For a first-release withdrawal, make a new child of the latest gh-pages tip omitting only preview, verify the restricted diff, and push normally. On a rejected push, repeat from the new tip. Never restore an old whole-site tree. To retire the integration completely, withdraw preview before reverting the four static publish steps. Do not rerun workflows from before this integration to publish the site.

The site is public even with noindex. A build ID is appended to the stylesheet, script and lazy data requests. Keep the reader/data shape compatible during cache turnover. Changes to the upstream daily shell need a fresh integration review for future Preview builds. The published reader continues consuming the existing data contract independently.


## Full academic surveys

The source folder `preview/survey-source/` contains exactly one independently accepted original standalone UTF-8 HTML file for each builder panel. Do not add drafts, audit notes, PDFs, media, executable resources, extra topics, symlinks or Library metadata. All 20 independently approved input hashes and deterministic published hashes are pinned in `scripts/preview-surveys-review.json` with no private identifiers. The normal release rejects incomplete manifests, test fixtures and hash mismatches. To prepare the manifest after all 20 hashes have been independently approved, pass the approved slug→SHA mapping (do not generate approvals automatically from candidate bytes):

```python
from pathlib import Path
from scripts.build_preview import panels
from scripts.survey_release import make_manifest
import json
approved = json.loads(Path("APPROVED_HASHES_PRIVATE_INPUT.json").read_text())
lock = make_manifest(Path("preview/survey-source"), panels, approved)
Path("scripts/preview-surveys-review.json").write_text(json.dumps(lock, indent=2, sort_keys=True)+"\n")
```

Inspect the diff, run the normal builder, offline browser tests and `python3 -m unittest discover -s tests -p test_preview_surveys_gate.py` before release. The manifest participates in the reader version. The transform accepts static semantic HTML only, rejects scripts, executable and embedded remote resources, inserts strict static CSP, noindex/noarchive, no-referrer and links returning to the same topic overview. The original bytes are unchanged, and reversing the deterministic insertions recovers the original scholarly text, formulas and anchors exactly. If a later candidate contains scripts or unsupported markup, re-review a compliant static original. Only transformed HTML files are built; source directory and approval manifest are not published to Pages. Test fixtures are never publishable. Do not commit local fixtures or private hash-input files.
