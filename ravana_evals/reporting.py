import html
import json
import os
import tempfile
from pathlib import Path

from ravana_evals.data import EvalError, reject_constant
from ravana_evals.engine import validate_report


def save(path, content):
    target = Path(path).expanduser()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=".ravana-evals-",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            stream.write(content + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except OSError as error:
        raise EvalError(
            "Cannot write output. Check the destination directory and permissions."
        ) from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_report(path):
    try:
        source = Path(path)
        if source.stat().st_size > 32 * 1024 * 1024:
            raise EvalError("Report exceeds the 32 MiB limit.")
        value = json.loads(
            source.read_text(encoding="utf-8"), parse_constant=reject_constant
        )
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        raise EvalError("Cannot read a valid report.") from error
    return validate_report(value)


def encode(value):
    return json.dumps(value, indent=2, ensure_ascii=True, allow_nan=False)


def percent(value):
    return "Pending" if value is None else f"{value * 100:.1f}%"


def render_html(report):
    report = validate_report(report)

    def escape(value):
        return html.escape(str(value), quote=True)

    summary = report["summary"]
    cards = "".join(
        f'<div class="metric"><span>{escape(label)}</span><strong>{escape(value)}</strong></div>'
        for label, value in (
            ("Macro score", percent(summary["score"])),
            ("Scored cases", f"{summary['scored']} / {summary['total']}"),
            ("Human review pending", summary["pending"]),
            ("Provider errors", summary["errors"]),
        )
    )
    rows = []
    for case in report["cases"]:
        score = percent(case["score"])
        width = round((case["score"] or 0) * 100, 3)
        checks = "".join(
            f"<li><b>{escape(check['type'])}</b> {escape(percent(check['score']))} / weight {escape(check['weight'])}</li>"
            for check in case["checks"]
        )
        texts = "".join(
            f"<h4>{escape(key.title())}</h4><pre>{escape(case[key])}</pre>"
            for key in ("system", "prompt", "output", "error")
            if key in case
        )
        rubrics = "".join(
            f"<h4>Human rubric</h4><p>{escape(check['rubric'])}</p>"
            + (
                f"<p>Reviewer: {escape(check['reviewer'])} / {escape(check.get('reason', ''))}</p>"
                if "reviewer" in check
                else ""
            )
            for check in case["checks"]
            if check["type"] == "human"
        )
        rows.append(
            f'<tr><td><details><summary>{escape(case["id"])}</summary><ul>{checks}</ul>{rubrics}{texts}</details></td><td>{escape(case["category"])}</td><td><span class="status">{escape(case["status"])}</span></td><td><b>{escape(score)}</b><div class="track"><i style="width:{width}%"></i></div></td><td>{escape(case["latency_ms"])} ms</td></tr>'
        )
    categories = "".join(
        f'<div class="category"><span>{escape(name)}</span><b>{escape(percent(values["score"]))}</b><small>{values["scored"]}/{values["total"]} scored</small></div>'
        for name, values in summary["categories"].items()
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer"><title>Ravana Evals / Evaluation Report</title><style>
:root{{color-scheme:dark;font-family:Arial,Helvetica,sans-serif;background:#101119;color:#edecf5}}*{{box-sizing:border-box}}body{{max-width:1200px;margin:auto;padding:42px 28px}}header{{display:flex;justify-content:space-between;border-bottom:1px solid #303040;padding-bottom:24px;gap:20px}}.brand{{font-weight:700;letter-spacing:2px;font-size:13px;color:#b5a0ff}}.tag{{font:11px monospace;color:#9d98ad}}h1{{font-size:clamp(36px,5vw,60px);font-weight:500;letter-spacing:-2px;margin:54px 0 14px}}p{{color:#a49fb6;line-height:1.8;font-size:14px}}.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:34px 0}}.metric{{border:1px solid #343143;border-radius:12px;padding:23px;background:#181721}}.metric span{{font-size:12px;color:#9e99ad}}.metric strong{{display:block;font:32px monospace;margin-top:15px}}.categories{{display:flex;gap:10px;flex-wrap:wrap;margin:24px 0 40px}}.category{{padding:14px 18px;background:#1c1a29;border-radius:8px;display:flex;gap:16px;align-items:center;font-size:12px}}.category b{{color:#bba6ff}}small{{color:#9690a7}}.table-wrap{{overflow:auto;border:1px solid #343143;border-radius:12px}}table{{border-collapse:collapse;width:100%;font-size:13px;min-width:690px}}th{{text-align:left;font-size:10px;text-transform:uppercase;letter-spacing:1px;color:#9c94ad;background:#1b1926}}th,td{{padding:20px;border-bottom:1px solid #2c2939;vertical-align:top}}tr:last-child td{{border-bottom:0}}summary{{cursor:pointer;font-weight:600}}li{{padding:6px 0;color:#b4adc6}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#0c0d14;padding:14px;border-radius:8px;max-width:540px}}.track{{height:3px;background:#342d49;min-width:90px;margin-top:10px}}.track i{{display:block;background:#b7a0ff;height:100%}}.status{{font:11px monospace;color:#b7a0ff}}footer{{margin-top:32px;font:11px/1.8 monospace;color:#8b849b;overflow-wrap:anywhere}}@media(max-width:700px){{.metrics{{grid-template-columns:1fr 1fr}}header{{flex-direction:column}}body{{padding:24px 18px}}}}
</style></head><body><header><span class="brand">RAVANA EVALS</span><span class="tag">OFFLINE REPORT / SCHEMA 1</span></header><h1>Evidence, not impressions.</h1><p>Provider: {escape(report.get("provider", "unknown"))} / Model: {escape(report.get("model") or "not applicable")}<br>Scores summarize completed cases only. Pending reviews and errors are excluded, not counted as passes.</p><div class="metrics">{cards}</div><div class="categories">{categories}</div><div class="table-wrap"><table><thead><tr><th>Case / expand for details</th><th>Category</th><th>Status</th><th>Score</th><th>Latency</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div><footer>Dataset fingerprint: {escape(report["dataset_sha256"])}<br>Fixture responses are hand-authored test data, not model performance. Automated checks measure specified constraints, not general intelligence. Reports may contain private text if explicitly included.</footer></body></html>"""
