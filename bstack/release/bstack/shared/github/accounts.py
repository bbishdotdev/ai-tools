def valid_login(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()
