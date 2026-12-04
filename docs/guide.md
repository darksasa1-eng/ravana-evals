# Ravana Evals guide

## Dataset format

Use UTF-8 JSONL with one case per line. Repository examples are English-only; the runner accepts Unicode prompts and responses in user-provided datasets.

```json
{"id":"format-01","category":"format","prompt":"Reply with exactly the word ready.","checks":[{"type":"exact","value":"ready"}]}
```

Each case needs a unique `id`, a nonempty `prompt`, and 1 to 32 `checks`. `category` defaults to `general`. An optional `system` string becomes the system instruction for endpoint requests. Files are limited to 10 MiB and 10000 cases; prompts and system strings are limited to 65536 characters each. IDs and category names are limited to 128 characters. Blank lines are ignored.

| Type | Fields | Meaning |
| :--- | :--- | :--- |
| `exact` | `value`, optional `case_sensitive` | Equality after trimming surrounding whitespace |
| `contains` | `value`, optional `case_sensitive` | Literal substring match |
| `excludes` | `value`, optional `case_sensitive` | Literal substring must be absent |
| `json` | optional `required_keys` | Strict JSON parsing; optional top-level object keys must exist |
| `length` | optional `min`, `max` | Inclusive Unicode code-point count, including whitespace |
| `human` | `rubric` | Manual score between 0 and 1, initially pending |

Each check has an optional positive `weight`, defaulting to 1. Case sensitivity defaults to true. Length bounds default to 0 and 65536. Non-finite weights and scores are rejected. A case supports at most one human rubric, which may describe several dimensions.

A JSON check does not validate value types, array lengths, semantic correctness, or a full JSON Schema. Markdown fences fail JSON checks. Nonstandard NaN and Infinity constants fail. JSON object duplicate-key handling follows Python's parser, which keeps the final value.

## Offline fixture run

```sh
mkdir -p results
ravana-evals validate datasets/starter.jsonl
ravana-evals run datasets/starter.jsonl --provider fixture --responses datasets/demo-responses.jsonl --output results/run.json --html results/run.html
```

Fixture files contain `id` and `output` string fields. IDs must be unique. A missing response becomes a provider error rather than an automatic pass. Token counts and latency are zero for fixtures. Fixture files are hand-authored integration data, not recorded model performance. The bundled responses deliberately include a formatting failure and two cases requiring human review.

## Connect an endpoint

Start a local server exposing the chat-completions API, then run:

```sh
ravana-evals run datasets/starter.jsonl --provider openai --base-url http://127.0.0.1:8080/v1 --model local-model --output results/local.json --html results/local.html
```

The adapter posts to the base URL followed by `/chat/completions`. It sends `model`, `messages`, `temperature: 0`, and `max_tokens`. The endpoint must return a string in `choices[0].message.content`. Streaming, tool calls, image inputs, alternate token-limit parameter names, and reasoning-only responses are not supported. Compatibility varies between servers.

For remote HTTPS endpoints, explicitly add `--allow-remote`. This authorizes sending prompts and system instructions outside the machine. Supply credentials through `RAVANA_API_KEY`, or select another environment-variable name with `--api-key-env`. Never put an API key in the base URL or commit it to a file.

Use your operating system's secure environment configuration to set credentials. The CLI intentionally does not accept a raw API-key argument. Local endpoints can run without a key if the server permits it.

`--workers` accepts 1 to 8, defaulting to 1. `--timeout` is a socket timeout from 0.1 to 300 seconds, defaulting to 30; it is not a total run deadline. `--max-tokens` accepts 1 to 32768, defaulting to 512. Responses are capped at 1 MiB each. Endpoint failures are not retried, and partial runs still produce reports with per-case errors. No request is made by validation, review, rendering, comparison, or fixture runs.

Changing concurrency can change observed latency. Providers may return different responses even at temperature zero. Provider charges are not estimated. Token counts are used only when the endpoint returns valid nonnegative usage values; otherwise they are zero, which can mean unavailable rather than free.

## Human review

Use the dataset rubric and the corresponding output to assign scores. Add `--include-text` during the run if private prompt and response text is needed in the review report. Without that flag, you must retain or obtain the output separately; omitted content cannot be recovered from the report.

Review files contain one JSON object per line:

```json
{"id":"explain-dns","score":0.9,"reviewer":"reviewer-01","reason":"Accurate and accessible analogy with one minor omission."}
```

Apply the bundled illustrative reviews to the bundled fixture run:

```sh
ravana-evals review results/run.json --scores datasets/demo-reviews.jsonl --output results/reviewed.json --html results/reviewed.html
```

Reviews must reference a case with one pending human check and no provider error. Duplicate review targets and already-reviewed checks are rejected. To revise a score, apply a new review to the original unreviewed report. Review application preserves the input report and requires a distinct output path. You can submit a subset of pending reviews and complete the rest later.

Reviewer names and reasons are stored in reports. Bundled review scores are examples only and must not be presented as independent quality assessments.

## Scoring

A completed case score is the weighted mean of its check scores. Automatic checks score 0 or 1. Human checks accept any finite score from 0 to 1. A case with a pending human check has no final score; its separate `automated_score` covers only automatic checks.

The overall score is the unweighted mean of completed case scores. Category scores use the same rule within each category. Pending and errored cases are excluded, never counted as passes or zeros. Always inspect `scored`, `total`, `pending`, and `errors` alongside the score. This macro-average gives each completed case equal influence regardless of how many checks it contains.

These checks measure explicit constraints, not general intelligence, translation quality, or broad language fluency. The small starter dataset is not a validated benchmark. Human scoring needs a documented rubric, reviewer calibration, and suitable sampling before supporting stronger claims.

## Regression gates

```sh
ravana-evals compare results/baseline.json results/candidate.json --tolerance 0.02
```

Comparison requires identical dataset fingerprints, identical case IDs, and fully scored reports without errors. Fingerprints cover dataset content, including prompts, rubrics, categories, and checks, with case order normalized by ID. Provider and model identifiers can differ. Comparison never runs a model.

A case is a regression when its score falls by more than the tolerance, measured on the 0 to 1 scale. The command returns 1 if any case regresses, even when the overall average improves. Comparisons are point estimates, not statistical significance tests, and do not test latency or token regressions. Human rubric consistency remains the reviewer's responsibility.

For a run-level gate, add `--min-score 0.8` to `run`. The gate fails when the overall score is lower than the threshold or any human review remains pending. Provider errors always return 2.

## Reports

JSON schema version 1 contains run metadata, the dataset fingerprint, per-case checks and metrics, and a recomputed summary. Reports are limited to 32 MiB when loaded by CLI review, render, or comparison. Text-inclusive runs can exceed this limit on large datasets; split those datasets into smaller runs before evaluation.

Reports omit prompts, system instructions, and outputs by default. IDs, categories, model identifiers, rubrics, human reviewer names, reasons, and metrics are still included. No automatic text redaction is promised. Treat reports as potentially sensitive.

```sh
ravana-evals render results/reviewed.json --output results/report.html
```

HTML reports work offline without JavaScript, external assets, or a web server. Expand a case to inspect its checks and any explicitly included text. Output directories must already exist. Output files use private permissions where supported and replace the destination atomically. Existing files are replaced, but output paths cannot resolve to input paths.

## Exit codes

| Code | Meaning |
| :--- | :--- |
| `0` | Command completed; a run may contain failed checks or pending reviews unless a gate was requested |
| `1` | Run score gate failed or comparison detected a regression |
| `2` | Invalid data or options, output failure, unsupported endpoint, or a run containing provider errors |
| `130` | User interruption |

Run `ravana-evals --help` or a subcommand's `--help` for the complete option list.
