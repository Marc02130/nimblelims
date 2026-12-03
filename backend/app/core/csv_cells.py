"""Make cell values safe to write into CSV files that staff open in a spreadsheet.

Excel, LibreOffice and Google Sheets evaluate a cell as a formula when its
text starts with ``=``, ``+``, ``-`` or ``@`` (also after leading whitespace
or invisible characters), or with a tab or carriage return. Imported and user-entered text must never
reach a downloaded CSV in that form.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

FORMULA_TRIGGERS = frozenset("=+-@\uff1d\uff0b\uff0d\uff20")
LEADING_CONTROL = frozenset("\t\r\n")
ESCAPE_PREFIX = "'"

_PLAIN_NUMBER = re.compile(r"-?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
_NUMERIC_TEXT = re.compile(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)


def _is_plain_number(text: str) -> bool:
    if not _PLAIN_NUMBER.fullmatch(text):
        return False
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


def _is_invisible(char: str) -> bool:
    return char.isspace() or unicodedata.category(char) in ("Cc", "Cf")


def is_formula_like(text: str) -> bool:
    """True when a spreadsheet could read ``text`` as a formula."""
    if not text or _is_plain_number(text):
        return False
    if text[0] in LEADING_CONTROL:
        return True
    for char in text:
        if not _is_invisible(char):
            return char in FORMULA_TRIGGERS
    return False


def neutralize_formula(value: Any) -> Any:
    """Escape a text cell that a spreadsheet would evaluate as a formula.

    Non-string scalars (numbers, booleans) and ``None`` pass through
    unchanged. Formula-like strings keep their full text behind a leading
    apostrophe so the spreadsheet shows them as text.
    """
    if not isinstance(value, str):
        return value
    if is_formula_like(value):
        return ESCAPE_PREFIX + value
    return value


def text_cell(value: Any) -> str:
    """Stringify any stored value and neutralize it for CSV output."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    return neutralize_formula(text)


def numeric_cell(value: Any) -> str:
    """Return ``value`` as a plain decimal string for CSV output.

    Blank (``None`` or whitespace-only text) becomes ``""``. Accepts finite
    ints, floats, and decimal text with an optional sign; a leading ``+`` is
    dropped. Raises ``ValueError`` for anything else, including booleans,
    NaN, infinity, units, and expressions.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ValueError("boolean is not a number")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("number is not finite")
        return repr(value)
    if not isinstance(value, str):
        raise ValueError("value is not a number")
    text = value.strip()
    if text == "":
        return ""
    if not _NUMERIC_TEXT.fullmatch(text):
        raise ValueError("value is not a number")
    if not math.isfinite(float(text)):
        raise ValueError("number is not finite")
    if text[0] == "+":
        text = text[1:]
    if not _is_plain_number(text):
        raise ValueError("value is not a number")
    return text
