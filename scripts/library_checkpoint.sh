#!/usr/bin/env bash
# Executed only in the opted-in, serialized daily job, after the worker pool drains.
set -euo pipefail
[[ "${LIBRARY_PERSIST:-}" == true && "$(git branch --show-current)" == main ]]
shopt -s nullglob
files=(library/{records,days,runs}/????-??-??.json data/arxiv/????-??-??.json)
for file in library/reports/*; do
  if [[ "$file" =~ ^library/reports/[0-9]{4}\.[0-9]{4,5}v[0-9]+-[0-9a-f]{16}\.(json|edit\.json|md)$ ]]; then
    files+=("$file")
  fi
done
for file in library/index.json data/arxiv/delivery.json; do
  if [[ -f "$file" ]]; then files+=("$file"); fi
done
if (( ${#files[@]} )); then
  printf '%s\0' "${files[@]}" | git add --pathspec-from-file=- --pathspec-file-nul
  if ! git diff --cached --quiet; then
    git commit --quiet -m "Paper library checkpoint $LIBRARY_DAY"
  fi
  # Do not rebase an active run onto different code or overwrite concurrent updates.
  git push --quiet origin HEAD:refs/heads/main
fi
