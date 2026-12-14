def valid_login(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def rejected_value(field, value):
    import json
    import re
    from cli_output import diagnostic_text
    if value is None:
        return f"{field} is missing"
    if not isinstance(value, str):
        return f"{field} is a {type(value).__name__}, expected text"
    if not value.strip():
        return f"{field} is blank"
    text = diagnostic_text(value)
    text = re.sub(r"(?i)(?:github_pat_|gh[pousr]_)[a-z0-9_]+|\S+://\S+|\S+@\S+", "[redacted]", text)
    safe = json.dumps(text[:100] + ("..." if len(text) > 100 else ""))
    return f"{field} was {safe}" + (" with nonprintable characters" if not value.isprintable() else "")
