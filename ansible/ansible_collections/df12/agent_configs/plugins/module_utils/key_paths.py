"""Parse escaped dotted key selections shared by JSON and TOML modules."""


def split_key_path(key: str) -> list[str]:
    """Split a dot-separated key path while preserving escaped dots.

    Parameters
    ----------
    key : str
        Dot-separated table/key path; a backslash escapes the following character,
        including a literal dot.

    Returns
    -------
    list[str]
        Path components in traversal order.

    Raises
    ------
    ValueError
        If the key path contains an empty component, such as a leading, trailing, or
        repeated unescaped dot.
    """
    parts: list[str] = []
    current: list[str] = []
    escaped = False
    for char in key:
        if escaped:
            current.append(char)
            escaped = False
            continue
        match char:
            case "\\":
                escaped = True
            case ".":
                parts.append("".join(current))
                current = []
            case _:
                current.append(char)
    if escaped:
        current.append("\\")
    parts.append("".join(current))
    if any(not part for part in parts):
        msg = "key must not contain empty path components"
        raise ValueError(msg)
    return parts
