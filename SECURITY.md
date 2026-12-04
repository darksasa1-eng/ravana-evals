# Security

Only the latest alpha release receives fixes. Use GitHub private vulnerability reporting for sensitive reports. If it is unavailable, request a private contact in an issue without disclosing vulnerability details.

Dataset validation, fixture evaluation, review, rendering, and comparison do not access the network. Endpoint evaluation sends prompts and system instructions to the endpoint you choose. Remote endpoints require explicit authorization with --allow-remote and must use HTTPS. Loopback endpoints can use HTTP.

Credentials are read from a named environment variable, never from a command-line API-key value. Redirects and environment-configured HTTP proxies are disabled to reduce credential leakage. Endpoint error bodies, raw exceptions, credentials, and base URLs are not copied into reports. There are no automatic retries, telemetry, or hidden update requests.

JSON reports omit prompts and outputs unless --include-text is explicitly selected. Reports still contain case identifiers, categories, model identifiers, human rubrics, reviewer names, reasons, and metrics. These may be sensitive. Text-inclusive reports are not automatically redacted. Review all reports before sharing.

Output files use owner-only permissions where supported and atomic replacement. Existing files at explicitly chosen output paths are replaced. Input paths and output paths must not resolve to the same destination. Concurrent filesystem changes are outside this protection.

HTML reports escape user content and contain no external scripts, images, fonts, or analytics. Report schemas and input sizes are validated, but reports are not signed and can be edited. Do not treat a report as tamper-proof evidence.

Only use trusted endpoint software and datasets you are authorized to send. A local endpoint may itself forward requests elsewhere. Worker concurrency and token limits can incur provider charges; consult your provider. Dataset fingerprints do not anonymize low-entropy or publicly guessable prompts.
