from dataclasses import dataclass
import json
import os
import re
import unicodedata


class CLIOutputError(ValueError):
    pass


@dataclass(frozen=True)
class ClaudeReply:
    value: str | dict
    models: tuple[str, ...]


def diagnostic_text(data):
    text = data.decode(errors="replace") if isinstance(data, bytes) else data
    text = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))", "", text)
    text = "".join(char for char in text if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cf"})
    text = re.sub(r'''(?im)(\b(?:proxy-)?authorization["']?[ \t]*:[ \t]*)[^\n]*''', r"\1[redacted]", text)
    for key, value in os.environ.items():
        if len(value) >= 8 and re.search(r"(?:TOKEN|SECRET|PASSWORD|API_KEY|ACCESS_KEY|CREDENTIAL)", key, re.IGNORECASE):
            text = text.replace(value, "[redacted]")
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[redacted]", text)
    return re.sub(r'''(?ix)(\b[\w-]*(?:token|secret|password|api[_-]?key|access[_-]?key|credential)[\w-]*["']?\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s"',;}]+)''',
                  lambda match: match[1] + (match[2][0] + "[redacted]" + match[2][0] if match[2][0] in "\"'" else "[redacted]"), text)


def command_failure(output, error):
    output_text = output.decode(errors="replace") if isinstance(output, bytes) else output
    error_text = error.decode(errors="replace") if isinstance(error, bytes) else error
    detail = error_text.strip() or output_text.strip()
    try:
        envelope = json.loads(output_text)
        if isinstance(envelope, dict) and (envelope.get("error") or envelope.get("errors")
                                           or envelope.get("is_error") is True or not error_text.strip()):
            value = envelope.get("error") or envelope.get("errors") or envelope.get("message")
            if envelope.get("is_error") is True:
                value = value or envelope.get("result")
            known_codes = {"rate_limit_error", "overloaded_error", "api_error", "insufficient_quota",
                           "authentication_error", "permission_error", "invalid_request_error", "not_found_error",
                           "connection_error", "timeout_error", "econnrefused", "econnreset", "enotfound", "eai_again"}
            parts, messages = [], []
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str):
                    messages.append(item)
                elif isinstance(item, dict):
                    for key in ("type", "code", "status", "status_code"):
                        field = item.get(key)
                        if ((key in {"type", "code"} and isinstance(field, str) and field.casefold() in known_codes)
                                or (key in {"status", "status_code"} and re.fullmatch(r"[1-5][0-9]{2}", str(field)))):
                            parts.append(f"{key}: {field}")
                    if isinstance(item.get("message"), str):
                        messages.append(item["message"])
            detail = "\n".join([*parts, *messages]).strip() or error_text
        elif not error_text.strip():
            detail = ""
    except ValueError:
        pass
    return diagnostic_text(detail).strip()[:2000] or "No error text was returned"


def _failure_hint(client, detail, exit_code):
    detail = detail.casefold()
    status = re.search(r'\b(?:http(?: status)?|status(?:_code)?|api error)["\s:=]*(401|429|5\d\d)\b', detail)
    http_status = f" (HTTP {status[1]})" if status else ""
    if any(word in detail for word in ("authenticat", "not logged in", "session expired", "oauth", "unauthorized")) or (status and status[1] == "401"):
        return (f"{client} could not use your login for this check. Confirm the saved headless command works in your terminal. "
                "If it does, BStack's launch settings may be incompatible with your login.")
    if any(word in detail for word in ("insufficient_quota", "quota exhausted", "quota exceeded", "exceeded your current quota", "credit balance", "insufficient credits")):
        return f"{client}'s provider reports exhausted quota or credits{http_status}. Check the account's usage and billing before retrying."
    if any(word in detail for word in ("connection_error", "connection error", "connection refused", "connection failed", "econnrefused", "econnreset", "enotfound", "eai_again", "getaddrinfo", "dns resolution", "network error", "network_error", "unable to connect")):
        return f"{client} could not connect to its provider. Check your network, proxy, and provider availability, then retry."
    if any(word in detail for word in ("rate_limit", "rate limit", "too many requests")) or (status and status[1] == "429"):
        return f"{client}'s provider hit a rate limit{http_status}. Wait for the limit to reset, then retry."
    if any(word in detail for word in ("overloaded", "service unavailable", "internal server error", "bad gateway")) or (status and status[1].startswith("5")):
        return f"{client}'s provider is busy or unavailable{http_status}. Check the provider's status and retry later."
    if any(word in detail for word in ("model not found", "unknown model", "model unavailable", "model not available", "model is not supported")):
        return f"The selected model is unavailable to {client}. Choose an exact model this account can run, then retry."
    if any(word in detail for word in ("unknown option", "unexpected argument", "unrecognized option", "unknown flag")):
        return f"{client} rejected a CLI argument. Check its --help output and the configured wrapper's {{args}} position."
    if "timed out" in detail or "timeout_error" in detail:
        return f"{client} did not answer before the time limit. Check your network and the provider's status, then retry."
    if any(word in detail for word in ("required executable not found", "command not found")):
        return f"{client} could not start because its executable was not found. Check the saved headless command and your PATH."
    if "api_error" in detail:
        return f"{client}'s provider reported a service error. Check the provider's status and retry later."
    if exit_code == 0:
        return f"{client} returned no usable answer."
    return f"{client} could not finish the request."


def failure_hint(client, output, error, exit_code=None):
    client = {"claude": "Claude", "codex": "Codex", "cursor": "Cursor", "grok": "Grok"}.get(client, client)
    detail = command_failure(output, error)
    hint = _failure_hint(client, detail, exit_code)
    status = f" Exit code: {exit_code}." if exit_code is not None else ""
    return f"{hint}{status} Details: {detail}"


def claude_reply(raw, *, structured):
    try:
        envelope = json.loads(raw)
    except (TypeError, ValueError) as error:
        raise CLIOutputError("Claude returned invalid JSON. The saved headless command must leave stdout for the CLI's JSON response and send its own messages to stderr.") from error
    if not isinstance(envelope, dict):
        raise CLIOutputError("Claude returned an invalid response envelope; expected one JSON object.")
    if "is_error" in envelope and type(envelope["is_error"]) is not bool:
        raise CLIOutputError("Claude returned an invalid response error flag; expected a boolean.")
    if envelope.get("is_error") is True:
        raise CLIOutputError(failure_hint("claude", raw, "", 0))
    field = "structured_output" if structured else "result"
    value = envelope.get(field)
    if not isinstance(value, dict if structured else str):
        raise CLIOutputError(f"Claude returned an invalid response: {field} must be {'an object' if structured else 'text'}.")
    usage = envelope.get("modelUsage", {})
    if not isinstance(usage, dict) or any(not name for name in usage):
        raise CLIOutputError("Claude returned invalid model usage in its response; expected an object keyed by model name.")
    return ClaudeReply(value, tuple(usage))
