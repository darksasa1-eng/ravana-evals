import json
import math
from pathlib import Path


class EvalError(Exception):
    pass


def number(value, label, minimum=0, maximum=1):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not minimum <= value <= maximum
    ):
        raise EvalError(
            f"{label} must be a finite number between {minimum} and {maximum}."
        )
    return value


def reject_constant(value):
    raise ValueError("Nonstandard JSON constant.")


def load_jsonl(path):
    path = Path(path)
    try:
        if path.stat().st_size > 10 * 1024 * 1024:
            raise EvalError("Input exceeds the 10 MiB limit.")
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise EvalError("Cannot read the input file as UTF-8.") from error
    rows = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line, parse_constant=reject_constant)
        except (ValueError, RecursionError) as error:
            raise EvalError(f"Invalid JSON on line {line_number}.") from error
        if not isinstance(item, dict):
            raise EvalError(f"Line {line_number} must contain a JSON object.")
        rows.append(item)
        if len(rows) > 10000:
            raise EvalError("Input exceeds the 10000-row limit.")
    if not rows:
        raise EvalError("The input file is empty.")
    return rows


def text(value, label, limit=65536):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise EvalError(
            f"{label} must be a nonempty string of at most {limit} characters."
        )
    return value


def validate_dataset(rows):
    if not isinstance(rows, list) or not rows:
        raise EvalError("The dataset must contain cases.")
    identifiers = set()
    for row in rows:
        if not isinstance(row, dict):
            raise EvalError("Each case must be an object.")
        identifier = text(row.get("id"), "Case id", 128)
        if identifier in identifiers:
            raise EvalError("Case identifiers must be unique.")
        identifiers.add(identifier)
        text(row.get("prompt"), "Prompt")
        text(row.get("category", "general"), "Category", 128)
        if "system" in row:
            text(row["system"], "System instruction")
        checks = row.get("checks")
        if not isinstance(checks, list) or not 1 <= len(checks) <= 32:
            raise EvalError("Each case needs between 1 and 32 checks.")
        human_count = 0
        for check in checks:
            if not isinstance(check, dict):
                raise EvalError("Each check must be an object.")
            kind = check.get("type")
            if kind not in ("exact", "contains", "excludes", "json", "length", "human"):
                raise EvalError("Unknown check type.")
            number(check.get("weight", 1), "Weight", 0.000001, 1000)
            if kind in ("exact", "contains", "excludes"):
                text(check.get("value"), "Check value")
                if not isinstance(check.get("case_sensitive", True), bool):
                    raise EvalError("case_sensitive must be a boolean.")
            if kind == "json":
                keys = check.get("required_keys", [])
                if (
                    not isinstance(keys, list)
                    or len(keys) > 128
                    or any(
                        not isinstance(key, str) or not key or len(key) > 128
                        for key in keys
                    )
                ):
                    raise EvalError("required_keys must be a list of nonempty strings.")
            if kind == "length":
                lower = check.get("min", 0)
                upper = check.get("max", 65536)
                if (
                    isinstance(lower, bool)
                    or isinstance(upper, bool)
                    or not isinstance(lower, int)
                    or not isinstance(upper, int)
                    or not 0 <= lower <= upper <= 1000000
                ):
                    raise EvalError(
                        "Length bounds must be ordered integers between 0 and 1000000."
                    )
            if kind == "human":
                text(check.get("rubric"), "Human rubric", 4096)
                human_count += 1
        if human_count > 1:
            raise EvalError("Use at most one human-review check per case.")
    return rows


def load_dataset(path):
    return validate_dataset(load_jsonl(path))


def load_responses(path):
    result = {}
    for row in load_jsonl(path):
        identifier = text(row.get("id"), "Response id", 128)
        if (
            identifier in result
            or not isinstance(row.get("output"), str)
            or len(row["output"]) > 1000000
        ):
            raise EvalError(
                "Responses need unique ids and string outputs of at most 1000000 characters."
            )
        result[identifier] = row["output"]
    return result
