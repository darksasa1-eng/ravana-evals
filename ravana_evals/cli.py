import argparse
import math
import os
import sys
from pathlib import Path

from ravana_evals import __version__
from ravana_evals.data import EvalError, load_dataset, load_jsonl, load_responses
from ravana_evals.engine import apply_reviews, compare_reports, evaluate
from ravana_evals.providers import FixtureProvider, OpenAIProvider
from ravana_evals.reporting import encode, load_report, render_html, save


def integer(minimum, maximum):
    def parse(value):
        try:
            result = int(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError("Expected an integer.") from error
        if not minimum <= result <= maximum:
            raise argparse.ArgumentTypeError(
                f"Expected an integer from {minimum} to {maximum}."
            )
        return result

    return parse


def decimal(minimum, maximum):
    def parse(value):
        try:
            result = float(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError("Expected a number.") from error
        if not math.isfinite(result) or not minimum <= result <= maximum:
            raise argparse.ArgumentTypeError(
                f"Expected a finite number from {minimum} to {maximum}."
            )
        return result

    return parse


def parser():
    root = argparse.ArgumentParser(
        prog="ravana-evals",
        description="Reproducible checks, human review, and private reports for language model evaluation.",
    )
    root.add_argument(
        "--version", action="version", version=f"ravana-evals {__version__}"
    )
    commands = root.add_subparsers(dest="command", required=True)
    validate = commands.add_parser(
        "validate", help="Validate a JSONL dataset without network access"
    )
    validate.add_argument("dataset", type=Path)
    run = commands.add_parser(
        "run", help="Evaluate a dataset using fixtures or a compatible endpoint"
    )
    run.add_argument("dataset", type=Path)
    run.add_argument("--provider", choices=("fixture", "openai"), required=True)
    run.add_argument(
        "--responses",
        type=Path,
        help="Hand-authored JSONL outputs for the offline fixture provider",
    )
    run.add_argument("--base-url", default="http://127.0.0.1:8080/v1")
    run.add_argument("--model", help="Model identifier accepted by your endpoint")
    run.add_argument(
        "--api-key-env",
        default="RAVANA_API_KEY",
        help="Environment variable name, never the API key itself",
    )
    run.add_argument(
        "--allow-remote",
        action="store_true",
        help="Authorize sending prompts to a remote HTTPS endpoint",
    )
    run.add_argument("--timeout", type=decimal(0.1, 300), default=30)
    run.add_argument("--max-tokens", type=integer(1, 32768), default=512)
    run.add_argument("--workers", type=integer(1, 8), default=1)
    run.add_argument(
        "--include-text",
        action="store_true",
        help="Include sensitive prompts and outputs in reports",
    )
    run.add_argument(
        "--min-score",
        type=decimal(0, 1),
        help="Fail when the score is below this value or review is incomplete",
    )
    run.add_argument("--output", type=Path)
    run.add_argument(
        "--html", type=Path, help="Also write a self-contained HTML report"
    )
    review = commands.add_parser(
        "review", help="Apply human scores without another model request"
    )
    review.add_argument("report", type=Path)
    review.add_argument("--scores", type=Path, required=True)
    review.add_argument("--output", type=Path, required=True)
    review.add_argument("--html", type=Path)
    compare = commands.add_parser(
        "compare", help="Detect per-case score regressions on an identical dataset"
    )
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("--tolerance", type=decimal(0, 1), default=0)
    compare.add_argument("--output", type=Path)
    render = commands.add_parser(
        "render", help="Render an existing report without network access"
    )
    render.add_argument("report", type=Path)
    render.add_argument("--output", type=Path, required=True)
    return root


def destinations(inputs, outputs):
    input_paths = {path.expanduser().resolve() for path in inputs if path is not None}
    output_paths = [path.expanduser().resolve() for path in outputs if path is not None]
    if len(output_paths) != len(set(output_paths)) or any(
        path in input_paths for path in output_paths
    ):
        raise EvalError(
            "Output destinations must be distinct and must not overwrite input files."
        )


def emit(report, output=None, html=None):
    if html:
        save(html, render_html(report))
    if output:
        save(output, encode(report))
        print(encode({"summary": report.get("summary", {}), "saved": True}))
    else:
        print(encode(report))


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "validate":
            cases = load_dataset(args.dataset)
            print(
                encode(
                    {
                        "valid": True,
                        "cases": len(cases),
                        "categories": sorted(
                            {case.get("category", "general") for case in cases}
                        ),
                    }
                )
            )
            return 0
        if args.command == "run":
            destinations([args.dataset, args.responses], [args.output, args.html])
            dataset = load_dataset(args.dataset)
            if args.provider == "fixture":
                if args.responses is None:
                    raise EvalError("The fixture provider requires --responses.")
                provider = FixtureProvider(load_responses(args.responses))
            else:
                if not args.model:
                    raise EvalError("The endpoint provider requires --model.")
                if args.responses:
                    raise EvalError(
                        "--responses is only used with the fixture provider."
                    )
                provider = OpenAIProvider(
                    args.base_url,
                    args.model,
                    os.environ.get(args.api_key_env, ""),
                    args.timeout,
                    args.max_tokens,
                    args.allow_remote,
                )
            result = evaluate(dataset, provider, args.workers, args.include_text)
            emit(result, args.output, args.html)
            summary = result["summary"]
            if summary["errors"]:
                return 2
            if args.min_score is not None and (
                summary["pending"]
                or summary["score"] is None
                or summary["score"] + 1e-12 < args.min_score
            ):
                return 1
            return 0
        if args.command == "review":
            destinations([args.report, args.scores], [args.output, args.html])
            result = apply_reviews(load_report(args.report), load_jsonl(args.scores))
            emit(result, args.output, args.html)
            return 0
        if args.command == "render":
            destinations([args.report], [args.output])
            save(args.output, render_html(load_report(args.report)))
            print(encode({"saved": True}))
            return 0
        destinations([args.baseline, args.candidate], [args.output])
        result = compare_reports(
            load_report(args.baseline), load_report(args.candidate), args.tolerance
        )
        if args.output:
            save(args.output, encode(result))
        print(encode(result))
        return int(bool(result["regressions"]))
    except EvalError as error:
        print(f"ravana-evals: {error}", file=sys.stderr)
        return 2


def entrypoint():
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        raise SystemExit(130)
    except BrokenPipeError:
        raise SystemExit(0)
