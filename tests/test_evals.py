import argparse
import contextlib
import copy
import io
import json
import stat
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

from ravana_evals.cli import decimal, destinations, integer, main
from ravana_evals.data import (
    EvalError,
    load_dataset,
    load_jsonl,
    load_responses,
    number,
    validate_dataset,
)
from ravana_evals.engine import (
    apply_reviews,
    compare_reports,
    evaluate,
    grade,
    validate_report,
)
from ravana_evals.providers import FixtureProvider, OpenAIProvider, endpoint
from ravana_evals.reporting import encode, load_report, render_html, save


def example(human=False):
    checks = [{"type": "exact", "value": "yes"}]
    if human:
        checks.append(
            {
                "type": "human",
                "weight": 2,
                "rubric": "Assess clarity using a score from zero to one.",
            }
        )
    return [
        {"id": "one", "prompt": "Reply yes.", "category": "format", "checks": checks}
    ]


def result(human=False, output="yes"):
    return evaluate(example(human), FixtureProvider({"one": output}))


class DataTests(unittest.TestCase):
    def write(self, content):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "input.jsonl"
        path.write_text(content, encoding="utf-8")
        return path

    def test_valid_dataset(self):
        self.assertEqual(validate_dataset(example())[0]["id"], "one")

    def test_empty_input(self):
        with self.assertRaises(EvalError):
            load_jsonl(self.write("\n"))

    def test_invalid_json(self):
        with self.assertRaises(EvalError):
            load_jsonl(self.write("{bad}"))

    def test_nonobject_line(self):
        with self.assertRaises(EvalError):
            load_jsonl(self.write("[]"))

    def test_blank_lines_allowed(self):
        self.assertEqual(len(load_jsonl(self.write('\n{"id":"one"}\n\n'))), 1)

    def test_missing_file(self):
        with self.assertRaises(EvalError):
            load_jsonl("/does-not-exist-ravana.jsonl")

    def test_input_size_limit(self):
        with patch.object(Path, "stat") as mocked:
            mocked.return_value.st_size = 11 * 1024 * 1024
            with self.assertRaises(EvalError):
                load_jsonl("unused")

    def test_duplicate_case_ids(self):
        with self.assertRaises(EvalError):
            validate_dataset(example() + example())

    def test_missing_prompt(self):
        cases = example()
        cases[0].pop("prompt")
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_no_checks(self):
        cases = example()
        cases[0]["checks"] = []
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_unknown_check(self):
        cases = example()
        cases[0]["checks"] = [{"type": "arbitrary-code"}]
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_nonfinite_weights(self):
        for value in (float("nan"), float("inf"), -1, 0, True):
            with self.subTest(value=value), self.assertRaises(EvalError):
                number(value, "Weight", 0.000001, 1000)

    def test_length_bounds(self):
        cases = example()
        cases[0]["checks"] = [{"type": "length", "min": 10, "max": 2}]
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_human_requires_rubric(self):
        cases = example()
        cases[0]["checks"] = [{"type": "human"}]
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_only_one_human_check(self):
        cases = example(True)
        cases[0]["checks"].append(cases[0]["checks"][-1])
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_invalid_case_sensitivity(self):
        cases = example()
        cases[0]["checks"][0]["case_sensitive"] = "false"
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_invalid_required_keys(self):
        cases = example()
        cases[0]["checks"] = [{"type": "json", "required_keys": [12]}]
        with self.assertRaises(EvalError):
            validate_dataset(cases)

    def test_unicode_input_is_supported(self):
        cases = example()
        cases[0]["prompt"] = "Reply with caf\u00e9."
        self.assertEqual(validate_dataset(cases), cases)

    def test_fixture_duplicate_ids(self):
        path = self.write('{"id":"one","output":"a"}\n{"id":"one","output":"b"}')
        with self.assertRaises(EvalError):
            load_responses(path)

    def test_starter_dataset(self):
        self.assertEqual(
            len(
                load_dataset(
                    Path(__file__).resolve().parents[1] / "datasets" / "starter.jsonl"
                )
            ),
            12,
        )


class ScoringTests(unittest.TestCase):
    def test_exact_trims_surrounding_whitespace(self):
        self.assertEqual(grade(" yes\n", {"type": "exact", "value": "yes"})["score"], 1)

    def test_exact_is_case_sensitive_by_default(self):
        self.assertEqual(grade("YES", {"type": "exact", "value": "yes"})["score"], 0)

    def test_casefold_option(self):
        self.assertEqual(
            grade("YES", {"type": "exact", "value": "yes", "case_sensitive": False})[
                "score"
            ],
            1,
        )

    def test_contains(self):
        self.assertEqual(
            grade("a blue sky", {"type": "contains", "value": "blue"})["score"], 1
        )

    def test_excludes(self):
        self.assertEqual(
            grade("safe", {"type": "excludes", "value": "secret"})["score"], 1
        )

    def test_valid_json_keys(self):
        self.assertEqual(
            grade('{"ready":false}', {"type": "json", "required_keys": ["ready"]})[
                "score"
            ],
            1,
        )

    def test_json_does_not_claim_value_validation(self):
        self.assertEqual(
            grade('{"ready":false}', {"type": "json", "required_keys": ["ready"]})[
                "score"
            ],
            1,
        )

    def test_json_rejects_fences(self):
        self.assertEqual(grade("```json\n{}\n```", {"type": "json"})["score"], 0)

    def test_json_rejects_nan(self):
        self.assertEqual(grade("NaN", {"type": "json"})["score"], 0)

    def test_json_array_without_keys(self):
        self.assertEqual(grade("[]", {"type": "json"})["score"], 1)

    def test_json_missing_key(self):
        self.assertEqual(
            grade("{}", {"type": "json", "required_keys": ["ready"]})["score"], 0
        )

    def test_length_inclusive(self):
        self.assertEqual(
            grade("abc", {"type": "length", "min": 3, "max": 3})["score"], 1
        )

    def test_human_is_pending(self):
        self.assertIsNone(
            grade("yes", {"type": "human", "rubric": "Assess clarity."})["score"]
        )

    def test_completed_score(self):
        self.assertEqual(result()["summary"]["score"], 1)

    def test_failed_score(self):
        self.assertEqual(result(output="no")["summary"]["score"], 0)

    def test_pending_excluded_not_passed(self):
        report = result(True)
        self.assertIsNone(report["summary"]["score"])
        self.assertEqual(report["summary"]["pending"], 1)
        self.assertEqual(report["cases"][0]["automated_score"], 1)

    def test_text_omitted_by_default(self):
        case = result()["cases"][0]
        self.assertNotIn("prompt", case)
        self.assertNotIn("output", case)

    def test_text_requires_opt_in(self):
        report = evaluate(example(), FixtureProvider({"one": "yes"}), include_text=True)
        self.assertEqual(report["cases"][0]["output"], "yes")

    def test_fixture_missing_response_is_error(self):
        report = evaluate(example(), FixtureProvider({}))
        self.assertEqual(report["summary"]["errors"], 1)
        self.assertIsNone(report["summary"]["score"])

    def test_unexpected_provider_error_sanitized(self):
        class Broken:
            name = "broken"

            def complete(self, case):
                raise RuntimeError("private-token-value")

        self.assertNotIn("private-token-value", encode(evaluate(example(), Broken())))

    def test_parallel_output_order(self):
        cases = example()
        cases.append({**cases[0], "id": "two"})
        report = evaluate(
            cases, FixtureProvider({"one": "yes", "two": "yes"}), workers=2
        )
        self.assertEqual([case["id"] for case in report["cases"]], ["one", "two"])

    def test_fingerprint_changes_with_prompt(self):
        first = result()
        cases = example()
        cases[0]["prompt"] = "Different prompt."
        second = evaluate(cases, FixtureProvider({"one": "yes"}))
        self.assertNotEqual(first["dataset_sha256"], second["dataset_sha256"])

    def test_weighted_human_review(self):
        report = apply_reviews(
            result(True),
            [
                {
                    "id": "one",
                    "score": 0.5,
                    "reviewer": "reviewer",
                    "reason": "Partly clear.",
                }
            ],
        )
        self.assertAlmostEqual(report["summary"]["score"], 2 / 3)

    def test_review_does_not_mutate_original(self):
        original = result(True)
        apply_reviews(
            original,
            [{"id": "one", "score": 1, "reviewer": "reviewer", "reason": "Clear."}],
        )
        self.assertEqual(original["summary"]["pending"], 1)

    def test_unknown_review_target(self):
        with self.assertRaises(EvalError):
            apply_reviews(
                result(True),
                [
                    {
                        "id": "missing",
                        "score": 1,
                        "reviewer": "reviewer",
                        "reason": "Clear.",
                    }
                ],
            )

    def test_duplicate_reviews_rejected(self):
        review = {"id": "one", "score": 1, "reviewer": "reviewer", "reason": "Clear."}
        with self.assertRaises(EvalError):
            apply_reviews(result(True), [review, review])

    def test_automatic_case_cannot_be_human_graded(self):
        with self.assertRaises(EvalError):
            apply_reviews(
                result(),
                [{"id": "one", "score": 1, "reviewer": "reviewer", "reason": "Clear."}],
            )

    def test_comparison_detects_regression(self):
        self.assertEqual(
            len(compare_reports(result(), result(output="no"))["regressions"]), 1
        )

    def test_comparison_tolerance(self):
        self.assertEqual(
            compare_reports(result(), result(output="no"), tolerance=1)["regressions"],
            [],
        )

    def test_comparison_rejects_pending(self):
        with self.assertRaises(EvalError):
            compare_reports(result(True), result(True))

    def test_comparison_rejects_different_datasets(self):
        second = result()
        second["dataset_sha256"] = "0" * 64
        with self.assertRaises(EvalError):
            compare_reports(result(), second)

    def test_report_recomputes_scores(self):
        report = result()
        report["summary"]["score"] = 0
        report["cases"][0]["score"] = 0
        self.assertEqual(validate_report(report)["summary"]["score"], 1)

    def test_report_rejects_nan(self):
        report = result()
        report["cases"][0]["checks"][0]["score"] = float("nan")
        with self.assertRaises(EvalError):
            validate_report(report)

    def test_report_rejects_duplicate_cases(self):
        report = result()
        report["cases"].append(copy.deepcopy(report["cases"][0]))
        with self.assertRaises(EvalError):
            validate_report(report)


class EndpointTests(unittest.TestCase):
    def test_local_http_allowed(self):
        self.assertEqual(
            endpoint("http://127.0.0.1:8080/v1", False),
            "http://127.0.0.1:8080/v1/chat/completions",
        )

    def test_remote_requires_approval(self):
        with self.assertRaises(EvalError):
            endpoint("https://example.org/v1", False)

    def test_remote_http_rejected(self):
        with self.assertRaises(EvalError):
            endpoint("http://example.org/v1", True)

    def test_remote_https_allowed_with_approval(self):
        self.assertTrue(
            endpoint("https://example.org/v1", True).endswith("/chat/completions")
        )

    def test_url_credentials_rejected(self):
        with self.assertRaises(EvalError):
            endpoint("https://user:password@example.org/v1", True)

    def test_query_rejected(self):
        with self.assertRaises(EvalError):
            endpoint("https://example.org/v1?token=private", True)

    def test_nonhttp_rejected(self):
        with self.assertRaises(EvalError):
            endpoint("file:///etc/passwd", True)

    def test_localhost_lookalike_not_trusted(self):
        with self.assertRaises(EvalError):
            endpoint("http://localhost.example.org/v1", False)

    def test_invalid_port(self):
        with self.assertRaises(EvalError):
            endpoint("http://localhost:bad/v1", False)

    def test_ipv6_loopback(self):
        self.assertIn("[::1]", endpoint("http://[::1]:8080/v1", False))

    def test_header_injection_rejected(self):
        with self.assertRaises(EvalError):
            OpenAIProvider(
                "http://localhost/v1", "test-model", api_key="key\nInjected: yes"
            )

    def test_missing_model_rejected(self):
        with self.assertRaises(EvalError):
            OpenAIProvider("http://localhost/v1", "")

    def test_network_failure_sanitized(self):
        with patch(
            "urllib.request.OpenerDirector.open",
            side_effect=urllib.error.URLError("private-key"),
        ):
            with self.assertRaises(EvalError) as error:
                OpenAIProvider("http://localhost/v1", "test-model").complete(
                    example()[0]
                )
        self.assertNotIn("private-key", str(error.exception))

    def test_real_local_endpoint_and_redirect_blocking(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, self.headers.get("Authorization"), body))
                if body["model"] == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "/leak")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "choices": [{"message": {"content": "yes"}}],
                            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                        }
                    ).encode()
                )

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/v1"
            response = OpenAIProvider(url, "test-model", api_key="test-only").complete(
                example()[0]
            )
            self.assertEqual(response.output, "yes")
            self.assertEqual(response.input_tokens, 3)
            self.assertEqual(seen[0][1], "Bearer test-only")
            with self.assertRaises(EvalError):
                OpenAIProvider(url, "redirect", api_key="test-only").complete(
                    example()[0]
                )
            self.assertEqual(len(seen), 2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class AdditionalBoundaryTests(unittest.TestCase):
    def endpoint_with_payload(self, payload):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = payload
        opener = MagicMock()
        opener.open.return_value = response
        return patch("urllib.request.build_opener", return_value=opener)

    def test_malformed_endpoint_payload(self):
        with self.endpoint_with_payload(b"not json"), self.assertRaises(EvalError):
            OpenAIProvider("http://localhost/v1", "test-model").complete(example()[0])

    def test_tool_only_output_is_rejected(self):
        payload = json.dumps({"choices": [{"message": {"content": None}}]}).encode()
        with self.endpoint_with_payload(payload), self.assertRaises(EvalError):
            OpenAIProvider("http://localhost/v1", "test-model").complete(example()[0])

    def test_oversize_endpoint_payload(self):
        with (
            self.endpoint_with_payload(b"x" * (1024 * 1024 + 1)),
            self.assertRaises(EvalError),
        ):
            OpenAIProvider("http://localhost/v1", "test-model").complete(example()[0])

    def test_invalid_usage_values_are_not_metrics(self):
        payload = json.dumps(
            {
                "choices": [{"message": {"content": "yes"}}],
                "usage": {"prompt_tokens": True, "completion_tokens": -2},
            }
        ).encode()
        with self.endpoint_with_payload(payload):
            response = OpenAIProvider("http://localhost/v1", "test-model").complete(
                example()[0]
            )
        self.assertEqual(response.input_tokens, 0)
        self.assertEqual(response.output_tokens, 0)

    def test_missing_report_check_score_rejected(self):
        report = result(True)
        report["cases"][0]["checks"][-1].pop("score")
        with self.assertRaises(EvalError):
            validate_report(report)

    def test_automatic_fractional_score_rejected(self):
        report = result()
        report["cases"][0]["checks"][0]["score"] = 0.5
        with self.assertRaises(EvalError):
            validate_report(report)

    def test_boolean_schema_version_rejected(self):
        report = result()
        report["schema_version"] = True
        with self.assertRaises(EvalError):
            validate_report(report)

    def test_empty_dataset_rejected(self):
        with self.assertRaises(EvalError):
            validate_dataset([])

    def test_completed_review_cannot_be_overwritten(self):
        review = {"id": "one", "score": 1, "reviewer": "reviewer", "reason": "Clear."}
        reviewed = apply_reviews(result(True), [review])
        with self.assertRaises(EvalError):
            apply_reviews(reviewed, [review])


class ReportingAndCliTests(unittest.TestCase):
    def invoke(self, arguments):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = main(arguments)
        return code, output.getvalue(), errors.getvalue()

    def test_html_escapes_text(self):
        report = evaluate(
            example(),
            FixtureProvider({"one": '<script>alert("x")</script>'}),
            include_text=True,
        )
        markup = render_html(report)
        self.assertNotIn("<script>", markup)
        self.assertIn("&lt;script&gt;", markup)

    def test_html_is_offline(self):
        markup = render_html(result())
        self.assertNotIn("<script", markup)
        self.assertNotIn("src=", markup)
        self.assertNotIn("https://", markup)

    def test_private_report_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            save(path, encode(result()))
            self.assertEqual(load_report(path)["summary"]["score"], 1)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_existing_symlink_not_followed(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Path(directory) / "original"
            original.write_text("keep")
            target = Path(directory) / "report"
            target.symlink_to(original)
            save(target, "new")
            self.assertEqual(original.read_text(), "keep")
            self.assertFalse(target.is_symlink())

    def test_output_cannot_overwrite_input(self):
        with self.assertRaises(EvalError):
            destinations([Path("input")], [Path("input")])

    def test_outputs_must_be_distinct(self):
        with self.assertRaises(EvalError):
            destinations([], [Path("output"), Path("output")])

    def test_schema_rejected(self):
        with self.assertRaises(EvalError):
            validate_report({"schema_version": 2})

    def test_invalid_numeric_cli_options(self):
        for value in ("nan", "inf", "-1", "invalid"):
            with (
                self.subTest(value=value),
                self.assertRaises(argparse.ArgumentTypeError),
            ):
                decimal(0, 1)(value)
        with self.assertRaises(argparse.ArgumentTypeError):
            integer(1, 8)("9")

    def test_validate_command(self):
        code, output, _ = self.invoke(["validate", "datasets/starter.jsonl"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["cases"], 12)

    def test_fixture_command(self):
        code, output, _ = self.invoke(
            [
                "run",
                "datasets/starter.jsonl",
                "--provider",
                "fixture",
                "--responses",
                "datasets/demo-responses.jsonl",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["summary"]["pending"], 2)

    def test_threshold_fails_pending(self):
        code, _, _ = self.invoke(
            [
                "run",
                "datasets/starter.jsonl",
                "--provider",
                "fixture",
                "--responses",
                "datasets/demo-responses.jsonl",
                "--min-score",
                "0",
            ]
        )
        self.assertEqual(code, 1)

    def test_missing_fixture_returns_two(self):
        code, _, _ = self.invoke(
            ["run", "datasets/starter.jsonl", "--provider", "fixture"]
        )
        self.assertEqual(code, 2)

    def test_endpoint_requires_model(self):
        code, _, _ = self.invoke(
            ["run", "datasets/starter.jsonl", "--provider", "openai"]
        )
        self.assertEqual(code, 2)

    def test_full_offline_workflow(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            run, reviewed, page = (
                base / name for name in ("run.json", "reviewed.json", "report.html")
            )
            code, _, _ = self.invoke(
                [
                    "run",
                    "datasets/starter.jsonl",
                    "--provider",
                    "fixture",
                    "--responses",
                    "datasets/demo-responses.jsonl",
                    "--output",
                    str(run),
                ]
            )
            self.assertEqual(code, 0)
            code, _, _ = self.invoke(
                [
                    "review",
                    str(run),
                    "--scores",
                    "datasets/demo-reviews.jsonl",
                    "--output",
                    str(reviewed),
                    "--html",
                    str(page),
                ]
            )
            self.assertEqual(code, 0)
            self.assertEqual(load_report(reviewed)["summary"]["scored"], 12)
            self.assertTrue(page.read_text().startswith("<!doctype html>"))
            self.assertEqual(
                self.invoke(["compare", str(reviewed), str(reviewed)])[0], 0
            )

    def test_missing_report_is_handled(self):
        code, _, _ = self.invoke(
            ["render", "missing-report.json", "--output", "results.html"]
        )
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
