import ipaddress
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from ravana_evals.data import EvalError


@dataclass(frozen=True)
class Response:
    output: str
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0


class FixtureProvider:
    name = "fixture"

    def __init__(self, responses):
        self.responses = responses

    def complete(self, case):
        if case["id"] not in self.responses:
            raise EvalError("No fixture response exists for this case.")
        return Response(self.responses[case["id"]], 0.0)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


def endpoint(base_url, allow_remote):
    try:
        parts = urllib.parse.urlsplit(base_url)
        host = parts.hostname
        _ = parts.port
    except ValueError as error:
        raise EvalError("Invalid endpoint URL.") from error
    if (
        not host
        or parts.scheme not in ("http", "https")
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise EvalError(
            "Use an HTTP or HTTPS base URL without credentials, query parameters, or fragments."
        )
    if any(ord(character) < 33 for character in base_url):
        raise EvalError(
            "Endpoint URLs cannot contain whitespace or control characters."
        )
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host.lower() == "localhost"
    if not local and not allow_remote:
        raise EvalError(
            "Remote endpoints require --allow-remote. Prompts will be sent to that endpoint."
        )
    if not local and parts.scheme != "https":
        raise EvalError("Remote endpoints must use HTTPS.")
    return urllib.parse.urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path.rstrip("/") + "/chat/completions",
            "",
            "",
        )
    )


class OpenAIProvider:
    name = "openai"

    def __init__(
        self,
        base_url,
        model,
        api_key="",
        timeout=30,
        max_tokens=512,
        allow_remote=False,
    ):
        self.url = endpoint(base_url, allow_remote)
        if (
            not isinstance(model, str)
            or not model.strip()
            or len(model) > 256
            or any(ord(char) < 32 for char in model)
        ):
            raise EvalError("A valid model identifier is required.")
        if len(api_key) > 8192 or any(
            ord(char) < 32 or ord(char) == 127 for char in api_key
        ):
            raise EvalError("The API key contains unsupported characters.")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.max_tokens = max_tokens

    def complete(self, case):
        messages = []
        if case.get("system"):
            messages.append({"role": "system", "content": case["system"]})
        messages.append({"role": "user", "content": case["prompt"]})
        body = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "temperature": 0,
                "max_tokens": self.max_tokens,
            }
        ).encode()
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(
            self.url, data=body, headers=headers, method="POST"
        )
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        )
        started = time.perf_counter()
        try:
            with opener.open(request, timeout=self.timeout) as response:
                payload = response.read(1024 * 1024 + 1)
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            if len(payload) > 1024 * 1024:
                raise EvalError("Endpoint response exceeded the 1 MiB limit.")
            data = json.loads(payload)
            output = data["choices"][0]["message"]["content"]
            if not isinstance(output, str):
                raise EvalError("Endpoint returned non-text content.")
            usage = data.get("usage") or {}
            if not isinstance(usage, dict):
                usage = {}

            def count(key):
                value = usage.get(key, 0)
                return (
                    value
                    if isinstance(value, int)
                    and not isinstance(value, bool)
                    and 0 <= value <= 1000000000
                    else 0
                )

            return Response(
                output, elapsed, count("prompt_tokens"), count("completion_tokens")
            )
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            raise EvalError(
                f"Endpoint returned HTTP {code}. Response details are omitted."
            ) from None
        except (urllib.error.URLError, OSError, TimeoutError):
            raise EvalError("Endpoint could not be reached or timed out.") from None
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            UnicodeError,
            RecursionError,
        ):
            raise EvalError(
                "Endpoint response does not match the supported chat-completions format."
            ) from None
