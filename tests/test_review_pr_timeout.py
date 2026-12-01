#!/usr/bin/env python3
"""Self-check for the review timeout path in .github/scripts/review_pr.py.

Run directly: `python tests/test_review_pr_timeout.py`
Starts a local HTTP server and drives the real retry, fallback, budget and
normal-response code paths. A timeout that is swallowed instead of raised
makes this check fail.
"""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import time

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / ".github" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import review_pr  # noqa: E402

GEMINI_BODY = json.dumps({
    "candidates": [
        {"content": {"parts": [{"text": json.dumps({"findings": []})}]}},
    ],
}).encode("utf-8")


class _Handler(http.server.BaseHTTPRequestHandler):
    delay = 0.0

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        time.sleep(self.delay)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(GEMINI_BODY)))
        self.end_headers()
        try:
            self.wfile.write(GEMINI_BODY)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass


def _serve(delay: float):
    handler = type("_Delayed", (_Handler,), {"delay": delay})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/v1beta"


def _use_base_url(url: str) -> None:
    review_pr.GEMINI_API_BASE = url


def test_timeout_names_endpoint_attempts_and_model():
    server, base = _serve(delay=5)
    _use_base_url(base)
    review_pr._set_review_budget(0)
    try:
        review_pr.call_gemini_json(
            "prompt", "key", model="gemini-4-argon", timeout=1, max_attempts=2
        )
    except review_pr.ReviewTimeoutError as exc:
        message = str(exc)
        assert base in message, message
        assert "generateContent" in message, message
        assert "model gemini-4-argon" in message, message
        assert "2 attempt(s)" in message, message
        print("PASS timeout diagnostic names endpoint, attempts and model")
    else:
        raise AssertionError("call_gemini_json swallowed a timeout")
    finally:
        server.shutdown()


def test_fallback_chain_does_not_swallow_timeout():
    server, base = _serve(delay=5)
    _use_base_url(base)
    review_pr._set_review_budget(0)
    original = review_pr._model_timeout_seconds
    review_pr._model_timeout_seconds = lambda *args, **kwargs: 1
    try:
        review_pr.call_gemini_with_fallback(
            "prompt", "key", models=("gemini-4-argon", "gemini-3.5-flash-lite")
        )
    except review_pr.ReviewTimeoutError as exc:
        message = str(exc)
        assert "gemini-3.5-flash-lite" in message, message
        assert "2 attempt(s)" in message, message
        print("PASS model chain re-raises the final model timeout")
    else:
        raise AssertionError("call_gemini_with_fallback swallowed a timeout")
    finally:
        review_pr._model_timeout_seconds = original
        server.shutdown()


def test_runtime_budget_fails_before_job_timeout():
    server, base = _serve(delay=30)
    _use_base_url(base)
    review_pr._set_review_budget(1)
    started = time.monotonic()
    try:
        review_pr.call_gemini_json(
            "prompt", "key", model="gemini-4-argon", timeout=30, max_attempts=2
        )
    except review_pr.ReviewTimeoutError as exc:
        elapsed = time.monotonic() - started
        message = str(exc)
        assert elapsed < 10, elapsed
        assert "budget of 1s" in message, message
        assert base in message, message
        assert "model gemini-4-argon" in message, message
        print(f"PASS runtime budget fails in {elapsed:.1f}s with a diagnostic")
    else:
        raise AssertionError("runtime budget did not stop the call")
    finally:
        review_pr._set_review_budget(0)
        server.shutdown()


def test_normal_response_still_returns_findings():
    server, base = _serve(delay=0)
    _use_base_url(base)
    review_pr._set_review_budget(0)
    try:
        parsed, model = review_pr.call_gemini_with_fallback(
            "prompt", "key", models=("gemini-4-argon",)
        )
        assert parsed == {"findings": []}, parsed
        assert model == "gemini-4-argon", model
        print("PASS normal response returns parsed findings via the live path")
    finally:
        server.shutdown()


def test_run_returns_two_and_writes_no_plan():
    original = review_pr.plan_pr_review
    timeout = review_pr.ReviewTimeoutError(
        "Timeout calling POST "
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-4-argon:generateContent (model gemini-4-argon) "
        "after 2 attempt(s) of 30s: timed out"
    )

    def _raise(**kwargs):
        raise timeout

    review_pr.plan_pr_review = _raise
    os.environ["GH_TOKEN"] = "test-token"
    output = pathlib.Path(tempfile.mkdtemp()) / "review-plan.json"
    errors = io.StringIO()
    try:
        with contextlib.redirect_stderr(errors):
            code = review_pr.run([
                "--repo", "owner/repo", "--pr", "1", "--out", str(output)
            ])
    finally:
        review_pr.plan_pr_review = original
    assert code == 2, code
    assert not output.exists(), output
    message = errors.getvalue()
    assert "REVIEW TIMED OUT" in message, message
    assert "gemini-4-argon" in message, message
    assert "exit code 2" in message, message
    print("PASS timed-out run exits 2 and writes no review plan")


def main() -> int:
    test_timeout_names_endpoint_attempts_and_model()
    test_fallback_chain_does_not_swallow_timeout()
    test_runtime_budget_fails_before_job_timeout()
    test_normal_response_still_returns_findings()
    test_run_returns_two_and_writes_no_plan()
    print("5/5 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
