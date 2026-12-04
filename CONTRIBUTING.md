# Contributing

Keep changes small and reproducible. Open an issue before adding a provider or scoring method.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
```

Use English in repository content. Do not add code comments or emojis. Runtime dependencies must remain limited to the Python standard library unless a specific proposal is accepted.

Add tests for successful and unsuccessful paths. Never commit credentials, real user conversations, or private reports. New providers must preserve explicit network authorization, bounded reads, timeouts, and sanitized failures.

Changes to scoring semantics require a schema or version decision and a reproducible test. Fixture scores are integration examples, not model-quality claims. Human rubrics should describe observable criteria rather than preferred writing style alone.
