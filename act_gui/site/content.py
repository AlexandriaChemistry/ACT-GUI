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
@brief The text pages of the website.

The text is not part of this program. It is in a directory with

- pages/NAME.html: the body of a page, reached as /about/NAME;
- news.html: the news, newest first, each item an h3 with what follows it;
- site.json, optional: {"about": [names of pages in the order of the menu]}.

A page starts with a comment that gives its title, <!-- title: People -->.
{{ref:Key}} in the text becomes the number of the paper with that key in
the database, and the papers are listed at the end of the page, or where
{{references}} is. The files are read at each request, so the text can be
changed without a restart; they are written by those who run the website
and go into the page as they are.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from .markup import esc

_TITLE = re.compile(r"\A\s*<!--\s*title:\s*(.*?)\s*-->", re.DOTALL)
_REF = re.compile(r"\{\{ref:([A-Za-z0-9_.:-]{1,60})\}\}")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
_NEWS_ITEM = re.compile(r"(?=<h3[\s>])", re.IGNORECASE)
REFERENCES = "{{references}}"


@dataclass
class TextPage:
    """!
    @brief A text page.
    """
    name: str
    title: str
    ## The body, with the references filled in
    html: str


class Content:
    """!
    @brief The directory with the text of the website.
    """

    def __init__(self, directory: Optional[Path]) -> None:
        """!
        @brief Note the directory.
        @param directory The directory, None for a website without text.
        """
        self.directory = directory

    def _read(self, path: Path) -> Optional[str]:
        """!
        @brief Read a file of the directory.
        @param path The file.
        @return The text, None if there is no such file.
        """
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def names(self) -> List[str]:
        """!
        @brief The pages that there are.
        @return Their names, in the order of site.json, then the others by name.
        """
        if self.directory is None or not (self.directory / "pages").is_dir():
            return []
        found = sorted(p.stem for p in (self.directory / "pages").glob("*.html")
                       if _NAME.match(p.stem))
        order: List[str] = []
        text = self._read(self.directory / "site.json")
        if text:
            try:
                listed = json.loads(text).get("about", [])
                order = [n for n in listed if isinstance(n, str) and n in found]
            except (ValueError, AttributeError):
                order = []
        return order + [n for n in found if n not in order]

    def title(self, name: str) -> str:
        """!
        @brief The title of a page, for the menu.
        @param name The name of the page.
        @return The title, the name if the page gives none.
        """
        text = self._read(self.directory / "pages" / (name + ".html")) if self.directory else None
        found = _TITLE.match(text or "")
        return found.group(1) if found else name.capitalize()

    def page(self, name: str, cite: Callable[[Sequence[str]], str]) -> Optional[TextPage]:
        """!
        @brief A page with its references.
        @param name The name of the page.
        @param cite A function that gives the list of the papers with the
        given keys as HTML, in that order.
        @return The page, None if there is none of that name.
        """
        if self.directory is None or not _NAME.match(name or ""):
            return None
        text = self._read(self.directory / "pages" / (name + ".html"))
        if text is None:
            return None
        found = _TITLE.match(text)
        title = found.group(1) if found else name.capitalize()
        return TextPage(name=name, title=title, html=fill_references(text, cite))

    def news(self, items: int = 0) -> str:
        """!
        @brief The news.
        @param items The number of items, newest first; zero for all.
        @return The HTML, empty if there is no news.
        """
        text = self._read(self.directory / "news.html") if self.directory else None
        if not text:
            return ""
        parts = [part for part in _NEWS_ITEM.split(_TITLE.sub("", text)) if part.strip()]
        return "".join(parts[:items] if items else parts)


def fill_references(text: str, cite: Callable[[Sequence[str]], str]) -> str:
    """!
    @brief Number the references of a text and list the papers.
    @param text The text with {{ref:Key}}.
    @param cite A function that gives the list of the papers with the given keys.
    @return The text with the numbers, and the list at {{references}} or at the end.
    """
    keys: List[str] = []

    def numbered(match: "re.Match[str]") -> str:
        key = match.group(1)
        if key not in keys:
            keys.append(key)
        return '<a class="cite" href="#references">%d</a>' % (keys.index(key) + 1)

    body = _REF.sub(numbered, text)
    listed = ('<h2 id="references">References</h2>' + cite(keys)) if keys else ""
    if REFERENCES in body:
        return body.replace(REFERENCES, listed)
    return body + listed


def menu(content: Content) -> str:
    """!
    @brief The list of the text pages, for the page About.
    @param content The text of the website.
    @return A list of links as HTML.
    """
    return "".join('<li><a href="/about/%s">%s</a></li>' % (esc(n), esc(content.title(n)))
                   for n in content.names())
