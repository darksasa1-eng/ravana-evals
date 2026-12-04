import copy
import hashlib
import json
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from ravana_evals.data import EvalError, number, reject_constant, text


def grade(output, check):
    kind = check["type"]
    result = {"type": kind, "weight": check.get("weight", 1), "score": None}
    if kind == "human":
        result.update({"status": "pending", "rubric": check["rubric"]})
        return result
    if kind in ("exact", "contains", "excludes"):
        actual, expected = output, check["value"]
        if not check.get("case_sensitive", True):
            actual, expected = actual.casefold(), expected.casefold()
        passed = (
            actual.strip() == expected.strip()
            if kind == "exact"
            else expected in actual
            if kind == "contains"
            else expected not in actual
        )
    elif kind == "length":
        passed = check.get("min", 0) <= len(output) <= check.get("max", 65536)
    elif kind == "json":
        try:
            value = json.loads(output, parse_constant=reject_constant)
            keys = check.get("required_keys", [])
            passed = (
                not keys
                or isinstance(value, dict)
                and all(key in value for key in keys)
            )
        except (ValueError, RecursionError):
            passed = False
    else:
        raise EvalError("Unsupported check type.")
    result.update({"status": "pass" if passed else "fail", "score": int(passed)})
    return result


def score_case(result):
    checks = result["checks"]
    known = [check for check in checks if check["score"] is not None]
    automatic = [check for check in known if check["type"] != "human"]
    result["automated_score"] = (
        sum(check["weight"] * check["score"] for check in automatic)
        / sum(check["weight"] for check in automatic)
        if automatic
        else None
    )
    result["score"] = (
        sum(check["weight"] * check["score"] for check in known)
        / sum(check["weight"] for check in known)
        if len(known) == len(checks) and known
        else None
    )
    result["status"] = "pending" if result["score"] is None else "complete"
    return result


def summarize(cases):
    scored = [case["score"] for case in cases if case["score"] is not None]
    latencies = [case["latency_ms"] for case in cases if case["status"] != "error"]
    categories = {}
    for category in sorted({case["category"] for case in cases}):
        members = [case for case in cases if case["category"] == category]
        scores = [case["score"] for case in members if case["score"] is not None]
        categories[category] = {
            "total": len(members),
            "scored": len(scores),
            "score": statistics.mean(scores) if scores else None,
        }
    return {
        "total": len(cases),
        "scored": len(scored),
        "pending": sum(case["status"] == "pending" for case in cases),
        "errors": sum(case["status"] == "error" for case in cases),
        "score": statistics.mean(scored) if scored else None,
        "mean_latency_ms": round(statistics.mean(latencies), 2) if latencies else None,
        "input_tokens": sum(case["input_tokens"] for case in cases),
        "output_tokens": sum(case["output_tokens"] for case in cases),
        "categories": categories,
    }


def evaluate(dataset, provider, workers=1, include_text=False):
    def run(case):
        result = {
            "id": case["id"],
            "category": case.get("category", "general"),
            "status": "error",
            "score": None,
            "automated_score": None,
            "latency_ms": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "checks": [],
        }
        if include_text:
            result["prompt"] = case["prompt"]
            if case.get("system"):
                result["system"] = case["system"]
        try:
            response = provider.complete(case)
            result.update(
                {
                    "latency_ms": response.latency_ms,
                    "input_tokens": response.input_tokens,
                    "output_tokens": response.output_tokens,
                    "checks": [
                        grade(response.output, check) for check in case["checks"]
                    ],
                }
            )
            if include_text:
                result["output"] = response.output
            return score_case(result)
        except EvalError as error:
            result["error"] = str(error)
        except Exception:
            result["error"] = (
                "Provider failed unexpectedly. Details are omitted to protect credentials."
            )
        return result

    with ThreadPoolExecutor(max_workers=workers) as executor:
        cases = list(executor.map(run, dataset))
    fingerprint = hashlib.sha256(
        json.dumps(
            sorted(dataset, key=lambda case: case["id"]),
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    from ravana_evals import __version__

    return {
        "schema_version": 1,
        "tool": "ravana-evals",
        "version": __version__,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset_sha256": fingerprint,
        "provider": provider.name,
        "model": getattr(provider, "model", None),
        "includes_text": include_text,
        "summary": summarize(cases),
        "cases": cases,
    }


def validate_report(report):
    if (
        not isinstance(report, dict)
        or type(report.get("schema_version")) is not int
        or report.get("schema_version") != 1
        or report.get("tool") != "ravana-evals"
    ):
        raise EvalError("Unsupported report schema.")
    fingerprint = report.get("dataset_sha256")
    if (
        not isinstance(fingerprint, str)
        or len(fingerprint) != 64
        or any(char not in "0123456789abcdef" for char in fingerprint)
    ):
        raise EvalError("Invalid dataset fingerprint.")
    cases = report.get("cases")
    if not isinstance(cases, list) or not cases or len(cases) > 10000:
        raise EvalError("Report must contain between 1 and 10000 cases.")
    seen = set()
    for case in cases:
        if not isinstance(case, dict):
            raise EvalError("Invalid report case.")
        identifier = text(case.get("id"), "Case id", 128)
        if identifier in seen:
            raise EvalError("Duplicate case id in report.")
        seen.add(identifier)
        text(case.get("category"), "Category", 128)
        if case.get("status") not in ("complete", "pending", "error"):
            raise EvalError("Invalid case status.")
        number(case.get("latency_ms"), "Latency", 0, 1000000000)
        for field in ("input_tokens", "output_tokens"):
            number(case.get(field), "Token count", 0, 1000000000)
        checks = case.get("checks")
        if not isinstance(checks, list) or len(checks) > 32:
            raise EvalError("Invalid report checks.")
        if case["status"] != "error" and not checks:
            raise EvalError("Non-error cases must contain checks.")
        human_count = 0
        for check in checks:
            if not isinstance(check, dict) or check.get("type") not in (
                "exact",
                "contains",
                "excludes",
                "json",
                "length",
                "human",
            ):
                raise EvalError("Invalid report check.")
            number(check.get("weight"), "Weight", 0.000001, 1000)
            if "score" not in check:
                raise EvalError("Check score is missing.")
            if check["score"] is not None:
                number(check["score"], "Check score")
                if check["type"] != "human" and check["score"] not in (0, 1):
                    raise EvalError("Automatic check scores must be zero or one.")
            elif check["type"] != "human":
                raise EvalError("Only human checks can have pending scores.")
            if check["type"] == "human":
                text(check.get("rubric"), "Rubric", 4096)
                human_count += 1
        if human_count > 1:
            raise EvalError("Multiple human checks are not supported.")
        if case["status"] != "error":
            score_case(case)
        else:
            case["score"] = None
    report["summary"] = summarize(cases)
    return report


def apply_reviews(report, reviews):
    result = validate_report(copy.deepcopy(report))
    cases = {case["id"]: case for case in result["cases"]}
    seen = set()
    for review in reviews:
        identifier = text(review.get("id"), "Review case id", 128)
        if identifier in seen or identifier not in cases:
            raise EvalError(
                "Reviews must reference unique case ids present in the report."
            )
        seen.add(identifier)
        number(review.get("score"), "Review score")
        reviewer = text(review.get("reviewer"), "Reviewer", 128)
        reason = text(review.get("reason"), "Review reason", 4096)
        case = cases[identifier]
        checks = [check for check in case["checks"] if check["type"] == "human"]
        if case["status"] == "error" or len(checks) != 1:
            raise EvalError(
                "Review target must have one human check and no provider error."
            )
        if checks[0]["score"] is not None:
            raise EvalError(
                "A review already exists. Use the original report to grade again."
            )
        checks[0].update(
            {
                "score": review["score"],
                "status": "reviewed",
                "reviewer": reviewer,
                "reason": reason,
            }
        )
        score_case(case)
    result["summary"] = summarize(result["cases"])
    return result


def compare_reports(baseline, candidate, tolerance=0):
    baseline = validate_report(copy.deepcopy(baseline))
    candidate = validate_report(copy.deepcopy(candidate))
    number(tolerance, "Tolerance")
    if baseline["dataset_sha256"] != candidate["dataset_sha256"]:
        raise EvalError("Reports must use the same dataset fingerprint.")
    old = {case["id"]: case for case in baseline["cases"]}
    new = {case["id"]: case for case in candidate["cases"]}
    if old.keys() != new.keys() or any(
        case["score"] is None for case in [*old.values(), *new.values()]
    ):
        raise EvalError(
            "Comparison requires identical case ids and fully scored reports without errors."
        )
    deltas = [
        {
            "id": key,
            "baseline": old[key]["score"],
            "candidate": new[key]["score"],
            "delta": new[key]["score"] - old[key]["score"],
        }
        for key in sorted(old)
    ]
    regressions = [case for case in deltas if case["delta"] < -tolerance - 1e-12]
    return {
        "schema_version": 1,
        "dataset_sha256": baseline["dataset_sha256"],
        "baseline_score": baseline["summary"]["score"],
        "candidate_score": candidate["summary"]["score"],
        "regressions": regressions,
        "cases": deltas,
    }
