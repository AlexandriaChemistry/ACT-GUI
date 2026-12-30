#
# This source file is part of the Alexandria Chemistry Toolkit.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
"""!
@file
@brief Text of the database and of visitors as HTML.

Everything that goes into a page passes through here. Text is escaped;
of the HTML that the database has in names and units only a few harmless
tags are kept.
"""
from __future__ import annotations

import html
import re
from typing import Optional

## The tags that names and units of the database may have
_TAGS = re.compile(r"&lt;(/?)(sub|sup|i|b|em)&gt;", re.IGNORECASE)
## A character reference such as &alpha; or &#945;
_ENTITY = re.compile(r"&amp;(#[0-9]{1,6}|#x[0-9a-fA-F]{1,5}|[A-Za-z][A-Za-z0-9]{1,30});")
_DIGITS = re.compile(r"(\d+)")
MINUS = "\u2212"


def esc(text: object) -> str:
    """!
    @brief Text for a page or for an attribute.
    @param text The text.
    @return The text with the characters of HTML escaped.
    """
    return html.escape("" if text is None else str(text), quote=True)


def safe_html(text: Optional[str]) -> str:
    """!
    @brief HTML of the database for a page.
    @param text A name or a unit, with tags such as sub and sup.
    @return The text escaped, with only those tags and the character
    references left as they are.
    """
    escaped = html.escape(text or "", quote=True)
    escaped = _TAGS.sub(lambda m: "<%s%s>" % (m.group(1), m.group(2).lower()), escaped)
    return _ENTITY.sub(r"&\1;", escaped)


def plain(text: Optional[str]) -> str:
    """!
    @brief HTML of the database as text, for a title.
    @param text A name with tags.
    @return The text without the tags and with the characters themselves.
    """
    return html.unescape(re.sub(r"<[^>]{0,20}>", "", text or ""))


def formula(text: str, charge: int = 0) -> str:
    """!
    @brief A formula with the numbers low and the charge high.
    @param text   The formula, C2H6O for instance.
    @param charge The charge of the compound.
    @return The HTML.
    """
    shown = _DIGITS.sub(r"<sub>\1</sub>", esc(re.sub(r"[-+]+$", "", text or "")))
    if charge:
        size = "" if abs(charge) == 1 else str(abs(charge))
        shown += "<sup>%s%s</sup>" % (size, "+" if charge > 0 else MINUS)
    return shown


def number(value: float, digits: int = 2) -> str:
    """!
    @brief A number with a fixed number of decimals and a real minus sign.
    @param value  The number.
    @param digits The number of decimals, at most 8.
    @return The text.
    """
    text = "%.*f" % (max(0, min(8, digits)), value)
    return MINUS + text[1:] if text.startswith("-") else text
