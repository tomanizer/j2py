"""Literal and keyword token translations."""

from __future__ import annotations

import ast
import json
import re

from j2py.config.loader import TranslationConfig
from j2py.translate.runtime.j2py_runtime import _j2py_int_to_float, _j2py_signed


def translate_literal(token: str, cfg: TranslationConfig) -> str:
    """Map a Java literal token to its Python equivalent."""
    if token in cfg.literal_map:
        return cfg.literal_map[token]

    # Long suffix: 100L, 0xFFL, 0b1010L → suffixless Python integer
    width = 32
    if re.match(r"^(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*)[Ll]$", token):
        width = 64
        token = token[:-1]

    # An integral decimal with a floating suffix is already rounded in Java.
    # Keep the original digits for a double and round a float directly to binary32.
    if re.fullmatch(r"[\d_]+[dD]", token):
        return token[:-1] + ".0"
    integral_float = re.fullmatch(r"([\d_]+)(?:\.[0_]*)?[fF]", token)
    if integral_float:
        digits = integral_float[1].replace("_", "").lstrip("0") or "0"
        if len(digits) <= 39:  # The largest finite Java float has 39 decimal digits.
            return repr(_j2py_int_to_float(int(digits)))

    # Float suffix: 1.0f, 1.0F → 1.0
    if re.match(r"^[\d.]+[fF]$", token):
        return token[:-1]

    # Double suffix: 1.0d → 1.0
    if re.match(r"^[\d.]+[dD]$", token):
        return token[:-1]

    # Java octal: 0777 → Python 0o777
    if re.fullmatch(r"0[0-7_]+", token):
        digits = token[1:].lstrip("_") or "0"
        token = f"0o{digits}"

    # The sign bit belongs to the literal, before any enclosing promotion.
    # For example, 0xffffffff + 0L is -1, but 0xffffffffL is 4294967295.
    digits = token.replace("_", "")
    if re.fullmatch(r"0(?:[xX][\da-fA-F]+|[bB][01]+|o[0-7]+)", digits):
        value = int(digits, 0)
        if value.bit_length() == width:
            return str(_j2py_signed(value, width))

    # Char literal: 'a' → "a", '"' → "\""
    if _is_character_literal(token):
        return json.dumps(java_character_literal_value(token), ensure_ascii=False)

    return token


def translate_string_literal(token: str) -> str:
    """Translate a Java string literal token into a Python string literal."""
    if not _is_text_block(token):
        return normalize_java_format_literal_expr(token)
    return _python_triple_quoted_string(
        _normalize_java_format_value(java_string_literal_value(token))
    )


def java_character_literal_value(token: str) -> str:
    """Return the runtime string value for a Java character literal."""
    try:
        value = ast.literal_eval(token)
    except (SyntaxError, ValueError):
        return token[1:-1]
    if not isinstance(value, str):
        return token[1:-1]
    return value


def _is_character_literal(token: str) -> bool:
    if len(token) < 3 or not token.startswith("'") or not token.endswith("'"):
        return False
    try:
        value = ast.literal_eval(token)
    except (SyntaxError, ValueError):
        return re.match(r"^'[^']'$", token) is not None or re.match(r"^'\\.'$", token) is not None
    return isinstance(value, str) and len(value) == 1


_JAVA_DECIMAL_GROUPING_FORMAT_RE = re.compile(
    r"%(?!%)(?P<prefix>(?:\d+\$)?[-#+ 0(]*),(?P<suffix>\d*(?:\.\d+)?[defgEFG])"
)


def normalize_java_format_literal_expr(format_arg: str) -> str:
    try:
        value = ast.literal_eval(format_arg)
    except (SyntaxError, ValueError):
        return format_arg
    if not isinstance(value, str):
        return format_arg
    normalized = _normalize_java_format_value(value)
    if normalized == value:
        return format_arg
    if format_arg.startswith(('"""', "'''")):
        return _python_triple_quoted_string(normalized)
    return json.dumps(normalized, ensure_ascii=False)


def _normalize_java_format_value(value: str) -> str:
    return _JAVA_DECIMAL_GROUPING_FORMAT_RE.sub(r"%\g<prefix>\g<suffix>", value)


def java_string_literal_value(token: str) -> str:
    """Return the runtime string value for Java string literals we translate."""
    if not _is_text_block(token):
        return str(ast.literal_eval(token))
    return _decode_text_block_escapes(_strip_text_block_indent(token))


def _is_text_block(token: str) -> bool:
    return token.startswith('"""') and token.endswith('"""')


def _strip_text_block_indent(token: str) -> str:
    content = token[3:-3].replace("\r\n", "\n").replace("\r", "\n")
    if content.startswith("\n"):
        content = content[1:]

    lines = content.split("\n")
    indents = [_indent_width(line) for line in lines if line.strip()]
    if lines and not lines[-1].strip():
        indents.append(_indent_width(lines[-1]))
    indent = min(indents, default=0)
    if indent:
        lines = [_remove_indent(line, indent) for line in lines]
    return "\n".join(lines)


def _indent_width(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _remove_indent(line: str, width: int) -> str:
    index = 0
    remaining = width
    while index < len(line) and remaining and line[index] in {" ", "\t"}:
        index += 1
        remaining -= 1
    return line[index:]


def _decode_text_block_escapes(content: str) -> str:
    escapes = {
        "b": "\b",
        "t": "\t",
        "n": "\n",
        "f": "\f",
        "r": "\r",
        '"': '"',
        "'": "'",
        "\\": "\\",
        "s": " ",
    }
    decoded: list[str] = []
    index = 0
    while index < len(content):
        char = content[index]
        if char != "\\" or index == len(content) - 1:
            decoded.append(char)
            index += 1
            continue

        escape = content[index + 1]
        if escape == "\n":
            index += 2
            continue
        if escape in escapes:
            decoded.append(escapes[escape])
            index += 2
            continue
        if escape in "01234567":
            max_len = 3 if escape in "0123" else 2
            end = index + 2
            while end < min(index + 1 + max_len, len(content)) and content[end] in "01234567":
                end += 1
            decoded.append(chr(int(content[index + 1 : end], 8)))
            index = end
            continue
        if escape == "u":
            match = re.match(r"u+([0-9a-fA-F]{4})", content[index + 1 :])
            if match is not None:
                decoded.append(chr(int(match.group(1), 16)))
                index += 1 + len(match.group(0))
                continue

        decoded.append(f"\\{escape}")
        index += 2
    return "".join(decoded)


def _python_triple_quoted_string(value: str) -> str:
    if any(ord(char) < 32 and char not in {"\n", "\t", "\r", "\f", "\b"} for char in value):
        return repr(value)

    delimiter = '"""'
    if delimiter in value or value.endswith('"'):
        delimiter = "'''"
    if delimiter in value or value.endswith(delimiter[0]):
        return repr(value)

    escaped = value.replace("\\", "\\\\")
    return f"{delimiter}{escaped}{delimiter}"
