# Ohana Research Preview

The public reader lives at [preview/](https://redbeancake.github.io/daily-robot-report/preview/).
Daily and library data stay in the parent site. The reader loads the public index and day shards on open. Reload an old tab to see a new edition. Reports and plates load on demand. No service worker. Bookmarks and preferences use the preview path. The browser may read the parent theme selection on first visit. Import and export cover local reading marks only.

## Release

1. Review the public inputs in `preview/` and the three public shell files. The release contains just index.html, library.js, library.css, topics.json, bench.json and guide.part. Keep sources and citations in the reviewed data. No original PDFs or image bundles. Keep experimental results out of this tree.
2. For a new topic add its slug, label, English name, question, match expression and relevant board names in topics.json. Each landscape or weekly section has a heading, prose and versioned references. Add new issue IDs without overwriting previous editions. A publication count describes index coverage. Route changes and revisions of previous interpretations require editorial review.
3. Review the diff before updating the corresponding SHA-256 entries in `scripts/preview-review.json`. Run `python3 scripts/build_preview.py NEW_EMPTY_PATH` with Node available. Any mismatched shell or content input stops the build. Inspect the six files as public Internet content. Static input hashes detect drift but do not establish publishing rights.
4. For a local check, extract a clean gh-pages tree excluding preview into a temporary site, build into its preview subfolder, then run `python3 tests/preview_reader.py SITE` with Playwright and Chrome. Run `python3 tests/preview_publish.py SITE` to simulate publication against a disposable bare repository.
5. Merging reviewed preview inputs into main starts **Publish Preview**. For a manual update run it from main with restore blank. The read-only job checks the build against current Pages data. Only the second job writes Pages. It rebuilds from the pinned commit without using artifacts from untrusted jobs. Check the Pages build and both live URLs afterwards. A push changing only scripts requires manual dispatch. No Pages write is triggered by pull requests.

## Isolation and recovery

The four existing public static publish steps replace the production tree including deletions, carrying only the existing preview tree ID. They never import the preview builder or require a preview artifact. Preview publication does the inverse. Both create a child of the observed Pages tip and push without force. A conflicting update triggers a fresh read, with retries only if the owned side has not changed. The preview queue is separate from the daily queue. No production deployment runs for an ordinary preview release.

To roll back, find a prior `preview: ` commit in the latest 100 commits on gh-pages and pass its full SHA as restore to **Publish Preview** on main. This writes only the old preview subtree over the current production root. For a first-release withdrawal, make a new child of the latest gh-pages tip omitting only preview, verify the restricted diff, and push normally. On a rejected push, repeat from the new tip. Never restore an old whole-site tree. To retire the integration completely, withdraw preview before reverting the four static publish steps. Do not rerun workflows from before this integration to publish the site.

The site is public even with noindex. A build ID is appended to the stylesheet, script and lazy data requests. Keep the reader/data shape compatible during cache turnover. Changes to the upstream daily shell need a fresh integration review for future Preview builds. The published reader continues consuming the existing data contract independently.
