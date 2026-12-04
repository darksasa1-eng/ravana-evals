<h1 align="center">Ravana Evals</h1>

<p align="center">Evidence, not impressions.</p>

<p align="center">
  <a href="https://github.com/darksasa1-eng/ravana-evals/actions/workflows/tests.yml"><img src="https://github.com/darksasa1-eng/ravana-evals/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-b9a2ff?style=flat&labelColor=191623" alt="Python 3.10 or newer">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-b9a2ff?style=flat&labelColor=191623" alt="MIT license"></a>
</p>

<p align="center">
  <a href="https://darksasa1-eng.github.io/ravana-evals/">Website</a> &nbsp; / &nbsp;
  <a href="https://darksasa1-eng.github.io/ravana-evals/demo.html">Fixture report</a> &nbsp; / &nbsp;
  <a href="docs/guide.md">Guide</a> &nbsp; / &nbsp;
  <a href="https://github.com/darksasa1-eng/ravana-evals/issues">Issues</a>
</p>

<p align="center"><img src="docs/assets/demo.gif" width="900" alt="Animated evaluation workflow showing a real offline fixture run and human review"></p>

Run repeatable language model checks, add human scores, and catch regressions before shipping. Use your own UTF-8 datasets with a local or remote OpenAI-compatible endpoint. No third-party runtime dependencies.

| Define | Evaluate | Decide |
| :--- | :--- | :--- |
| Six check types and weighted rubrics | Bounded concurrency and private reports | Per-case regression gates and offline HTML |

## Install

Python 3.10 or newer. Distributed from source; no verified PyPI release yet.

```sh
git clone https://github.com/darksasa1-eng/ravana-evals.git
cd ravana-evals
python -m venv .venv
. .venv/bin/activate
python -m pip install .
```

On Windows, activate with `.venv\Scripts\activate`. On Termux, install Python, python-pip, and Git first.

## Try it offline

```sh
mkdir -p results
ravana-evals run datasets/starter.jsonl --provider fixture --responses datasets/demo-responses.jsonl --output results/run.json --html results/run.html
```

The 12 starter cases and responses are hand-authored examples, not a validated benchmark or model performance claim. One response deliberately fails formatting checks; two cases await human review.

## Evaluate an endpoint

```sh
ravana-evals run datasets/starter.jsonl --provider openai --base-url http://127.0.0.1:8080/v1 --model local-model --output results/model.json
```

Remote HTTPS endpoints require `--allow-remote`. Read credentials from `RAVANA_API_KEY`, never a raw command-line key. Prompts and outputs are omitted from reports unless `--include-text` is selected.

## Review and compare

```sh
ravana-evals review results/run.json --scores datasets/demo-reviews.jsonl --output results/reviewed.json --html results/reviewed.html
ravana-evals compare results/reviewed.json results/reviewed.json
```

The self-comparison verifies the offline workflow. For regression testing, compare separate baseline and candidate runs on the same dataset. Pending reviews and provider errors block comparison. Scores summarize completed cases only, so always check coverage.

[Dataset format and scoring](docs/guide.md) · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT License](LICENSE)

Alpha release. Automated constraints do not measure general intelligence or language fluency. Built by [Sasa Dev](https://github.com/darksasa1-eng).
