# Vendored EGM PR reviewer

`.github/scripts/review_pr.py` and `.gemini/styleguide.md` (structure) originate from
[google/elephant-goldfish-model](https://github.com/google/elephant-goldfish-model)
at commit `ef27af6b1d76901d09bb346eea62ce377546052f` (Apache-2.0, Copyright 2026
Google LLC). Keep the license header when editing.

Wardrobe owns `.gemini/styleguide.md` content and `.gemini/config.yaml`; the Python
file stays a vendored copy so upstream fixes can be re-applied mechanically.

## Deliberate deviations from upstream

Exactly one functional patch is applied on top of the vendored file:

1. `--enforce-template` CLI flag (upstream hard-codes the PR-template gate to on).
   `plan_pr_review(..., enforce_template=...)` forwards it to
   `evaluate_sweep_gate(enforce_template=...)`. The workflow passes the flag only
   when repo variable `EGM_ENFORCE_PR_TEMPLATE` is `true`, because wardrobe has no
   PR template yet.
2. Cosmetic: both prompt builders say ``Canonical Repository File Inventory
   (`default branch`)`` instead of ``(`main`)`` — wardrobe's default branch is
   `master`.
3. Timeout diagnostics: `_urlopen_json_with_retry` names the endpoint, attempt
   count and model in its final error, raises `ReviewTimeoutError` for timeouts,
   and `review_pr.py` accepts `--runtime-budget-seconds` so the run exits
   non-zero with a diagnostic before the job's `timeout-minutes` cancels it.

Run `.github/scripts/sync_egm_upstream.py` to re-vendor: it downloads the pinned
upstream revision, applies the two changes above, and fails if the result differs
from the checked-in file (or prints the diff for review after a bump).

## Upstream workflow differences (wardrobe copy)

* Default branch `master` instead of `main`.
* The `workflow_run` fallback is dropped: wardrobe has no `Tests` workflow to wait for.
* `MAINTAINERS_TEAM` defaults to empty instead of `egm-maintainers`: wardrobe has
  no team, so clean handoffs post a comment and add `triage: passed` without routing.
* A `checklist` job runs the deterministic hygiene checks without any model key.
