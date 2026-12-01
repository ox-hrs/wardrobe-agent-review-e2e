#!/usr/bin/env python3
"""Re-vendor .github/scripts/review_pr.py from google/elephant-goldfish-model.

Downloads the pinned upstream revision, applies the documented wardrobe patcheil
(see EGM_VENDOR.md), and verifies the result against the checked-in vendored copy.

Usage:
  python .github/scripts/sync_egm_upstream.py            # verify (default)
  python .github/scripts/sync_egm_upstream.py --write    # rewrite the vendored copy
  python .github/scripts/sync_egm_upstream.py --ref main # diff against another ref
"""

from __future__ import annotations

import argparse
import base64
import difflib
import pathlib
import subprocess
import sys

UPSTREAM_REPO = "google/elephant-goldfish-model"
UPSTREAM_REF = "ef27af6b1d76901d09bb346eea62ce377546052f"
UPSTREAM_PATH = ".github/scripts/review_pr.py"
VENDORED_PATH = pathlib.Path(__file__).resolve().parent / "review_pr.py"

# 1. Prompt wording follows the actual default branch, which differs per repo.
INVENTORY_OLD = "## Canonical Repository File Inventory (`main`)"
INVENTORY_NEW = "## Canonical Repository File Inventory (`default branch`)"
INVENTORY_COUNT = 2

# 2. The PR-template gate becomes opt-in instead of hard-coded on.
FLAG_OLD = '  parser.add_argument("--force-manual", action="store_true")\n'
FLAG_NEW = (
    '  parser.add_argument("--force-manual", action="store_true")\n'
    '  parser.add_argument(\n'
    '      "--enforce-template",\n'
    '      action="store_true",\n'
    '      help="Require the canonical PR template headings before reviewing.",\n'
    '  )\n'
)
CALL_OLD = "      force_manual=args.force_manual,\n  )"
CALL_NEW = (
    "      force_manual=args.force_manual,\n"
    "      enforce_template=args.enforce_template,\n  )"
)
SIGNATURE_OLD = (
    "    force_manual: bool = False,\n"
    "    llm_caller: Callable[[str], Mapping[str, Any]] | None = None,\n"
    ") -> dict[str, Any]:\n"
    '  """Computes the end-to-end two-pass review plan without GitHub mutations."""'
)
SIGNATURE_NEW = (
    "    force_manual: bool = False,\n"
    "    enforce_template: bool = True,\n"
    "    llm_caller: Callable[[str], Mapping[str, Any]] | None = None,\n"
    ") -> dict[str, Any]:\n"
    '  """Computes the end-to-end two-pass review plan without GitHub mutations."""'
)
GATE_OLD = (
    "      include_drafts=repo_config.include_drafts,\n"
    "      force_manual=force_manual,\n"
    "  )"
)
GATE_NEW = (
    "      include_drafts=repo_config.include_drafts,\n"
    "      force_manual=force_manual,\n"
    "      enforce_template=enforce_template,\n"
    "  )"
)

TIMEOUT_STATE_OLD = (
    "def _retry_delay_seconds(\n"
    "    attempt: int, headers: Mapping[str, str] | None = None\n"
    ") -> float:"
)
TIMEOUT_STATE_NEW = (
    "_REVIEW_BUDGET_SECONDS = 0.0\n"
    "_REVIEW_DEADLINE: float | None = None\n"
    "\n"
    "\n"
    "class ReviewTimeoutError(RuntimeError):\n"
    '  """Raised when review calls time out or the run outlives its runtime budget."""\n'
    "\n"
    "\n"
    "def _set_review_budget(seconds: float) -> None:\n"
    "  global _REVIEW_BUDGET_SECONDS, _REVIEW_DEADLINE\n"
    "  _REVIEW_BUDGET_SECONDS = float(seconds)\n"
    "  _REVIEW_DEADLINE = (\n"
    "      time.monotonic() + _REVIEW_BUDGET_SECONDS\n"
    "      if _REVIEW_BUDGET_SECONDS > 0\n"
    "      else None\n"
    "  )\n"
    "\n"
    "\n"
    "def _retry_delay_seconds(\n"
    "    attempt: int, headers: Mapping[str, str] | None = None\n"
    ") -> float:"
)

RETRY_OLD = '''def _urlopen_json_with_retry(
    req: urllib.request.Request,
    *,
    timeout: int,
    max_attempts: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Any, dict[str, str]]:
  """Executes an HTTP JSON request with bounded retry on transient failures."""
  last_exc: Exception | None = None
  for attempt in range(max_attempts):
    try:
      with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
      last_exc = exc
      err_headers = dict(exc.headers.items()) if exc.headers else {}
      if exc.code in RETRYABLE_HTTP_STATUSES and attempt + 1 < max_attempts:
        sleep_fn(_retry_delay_seconds(attempt, err_headers))
        continue
      detail = ""
      try:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
      except Exception:  # noqa: BLE001
        detail = ""
      raise RuntimeError(
          f"HTTP {exc.code} from {req.get_method()} {req.full_url}: {detail}"
      ) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
      last_exc = exc
      if attempt + 1 < max_attempts:
        sleep_fn(_retry_delay_seconds(attempt))
        continue
      reason = getattr(exc, "reason", exc)
      raise RuntimeError(
          f"Network error calling {req.full_url}: {reason}"
      ) from exc
  raise RuntimeError(f"Request failed after {max_attempts} attempts: {last_exc}")'''

RETRY_NEW = '''def _urlopen_json_with_retry(
    req: urllib.request.Request,
    *,
    timeout: int,
    max_attempts: int = 3,
    describe: str = "",
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Any, dict[str, str]]:
  """Executes an HTTP JSON request with bounded retry on transient failures."""
  label = f" ({describe})" if describe else ""
  for attempt in range(max_attempts):
    attempt_timeout = float(timeout)
    if _REVIEW_DEADLINE is not None:
      remaining = _REVIEW_DEADLINE - time.monotonic()
      if remaining <= 0:
        raise ReviewTimeoutError(
            f"Review runtime budget of {_REVIEW_BUDGET_SECONDS:g}s exhausted "
            f"before attempt {attempt + 1}/{max_attempts} of "
            f"{req.get_method()} {req.full_url}{label}"
        )
      attempt_timeout = min(attempt_timeout, max(0.1, remaining))
    try:
      with urllib.request.urlopen(req, timeout=attempt_timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
      err_headers = dict(exc.headers.items()) if exc.headers else {}
      if exc.code in RETRYABLE_HTTP_STATUSES and attempt + 1 < max_attempts:
        sleep_fn(_retry_delay_seconds(attempt, err_headers))
        continue
      detail = ""
      try:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
      except Exception:  # noqa: BLE001
        detail = ""
      raise RuntimeError(
          f"HTTP {exc.code} from {req.get_method()} {req.full_url}{label} "
          f"after {attempt + 1} attempt(s): {detail}"
      ) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
      if attempt + 1 < max_attempts:
        sleep_fn(_retry_delay_seconds(attempt))
        continue
      reason = getattr(exc, "reason", exc)
      timed_out = (
          isinstance(exc, TimeoutError)
          or isinstance(getattr(exc, "reason", None), TimeoutError)
          or "timed out" in str(reason).lower()
      )
      error_class = ReviewTimeoutError if timed_out else RuntimeError
      kind = "Timeout" if timed_out else "Network error"
      raise error_class(
          f"{kind} calling {req.get_method()} {req.full_url}{label} after "
          f"{attempt + 1} attempt(s) of {attempt_timeout:g}s: {reason}"
      ) from exc
  raise RuntimeError(f"Request failed after {max_attempts} attempts")'''

GEMINI_CALL_OLD = '''  raw, _ = _urlopen_json_with_retry(
      req, timeout=timeout, max_attempts=max_attempts, sleep_fn=sleep_fn
  )'''

GEMINI_CALL_NEW = '''  raw, _ = _urlopen_json_with_retry(
      req,
      timeout=timeout,
      max_attempts=max_attempts,
      describe=f"model {model}",
      sleep_fn=sleep_fn,
  )'''

BUDGET_ARG_OLD = '''  args = parser.parse_args(argv)

  github_token = os.environ.get("GH_TOKEN", "").strip()'''

BUDGET_ARG_NEW = '''  parser.add_argument(
      "--runtime-budget-seconds",
      type=int,
      default=0,
      help="Exit non-zero before this many seconds elapse (0 disables).",
  )
  args = parser.parse_args(argv)
  _set_review_budget(args.runtime_budget_seconds)

  github_token = os.environ.get("GH_TOKEN", "").strip()'''

TIMEOUT_EXIT_OLD = '''if __name__ == "__main__":
  raise SystemExit(main())'''

TIMEOUT_EXIT_NEW = '''def run(argv: Sequence[str] | None = None) -> int:
  try:
    return main(argv)
  except ReviewTimeoutError as exc:
    sys.stderr.write(f"REVIEW TIMED OUT: {exc}\\nexit code 2\\n")
    return 2


if __name__ == "__main__":
  raise SystemExit(run())'''

PATCHES: list[tuple[str, str, int]] = [
    (INVENTORY_OLD, INVENTORY_NEW, INVENTORY_COUNT),
    (FLAG_OLD, FLAG_NEW, 1),
    (CALL_OLD, CALL_NEW, 1),
    (SIGNATURE_OLD, SIGNATURE_NEW, 1),
    (GATE_OLD, GATE_NEW, 1),
    (TIMEOUT_STATE_OLD, TIMEOUT_STATE_NEW, 1),
    (RETRY_OLD, RETRY_NEW, 1),
    (GEMINI_CALL_OLD, GEMINI_CALL_NEW, 1),
    (BUDGET_ARG_OLD, BUDGET_ARG_NEW, 1),
    (TIMEOUT_EXIT_OLD, TIMEOUT_EXIT_NEW, 1),
]


def fetch_upstream(ref: str) -> str:
    """Downloads the upstream file at `ref` via `gh api` (no network libs)."""
    try:
        result = subprocess.run(
            [
                "gh",
                "api",
                f"repos/{UPSTREAM_REPO}/contents/{UPSTREAM_PATH}?ref={ref}",
                "--jq",
                ".content",
            ],
            capture_output=True,
            check=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"gh api failed for {ref}: {exc.stderr.strip()}")
    return base64.b64decode(result.stdout.strip()).decode("utf-8")


def apply_patches(text: str) -> str:
    for old, new, expected in PATCHES:
        found = text.count(old)
        if found != expected:
            raise SystemExit(
                f"patch anchor mismatch for {old.splitlines()[0][:60]!r}: "
                f"found {found}, expected {expected}"
            )
        text = text.replace(old, new)
    return text


def diff_text(old: str, new: str) -> str:
    return "\n".join(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile="upstream",
            tofile="vendored",
            lineterm="",
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default=UPSTREAM_REF, help="upstream ref to fetch")
    parser.add_argument("--write", action="store_true", help="overwrite the vendored copy")
    args = parser.parse_args(argv)

    upstream = fetch_upstream(args.ref)
    patched = apply_patches(upstream)
    vendored = VENDORED_PATH.read_text(encoding="utf-8")

    if args.ref != UPSTREAM_REF:
        print(diff_text(vendored, patched))
        return 0

    if patched == vendored:
        print(f"vendored copy matches upstream {args.ref}")
        return 0

    print(diff_text(vendored, patched))
    if args.write:
        VENDORED_PATH.write_text(patched, encoding="utf-8")
        print(f"wrote {VENDORED_PATH}")
        return 0
    print("use --write to apply, or re-run after an intentional re-vendor", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
