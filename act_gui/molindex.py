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
@brief Where the compounds are in a molprop file, such that one compound
can be read without reading the file up to it.

A molprop file with the calculations of many compounds can be a gigabyte.
Reading it as XML up to the compound that is asked for takes tens of
seconds, each time that the page shows the structure of a point of a plot.
The places of the compounds are found once for each file instead, by a
search for the tags in the bytes of the file, which takes a second for a
gigabyte, and then only the part of the file with the compound is read.

Not every XML file can be treated like this: a file in an encoding that is
not a superset of ASCII, or one with comments or sections of character data
that hold tags, cannot. For a file of which the tags are not found as
expected, molecules() tells so and the file is to be read as a whole.
"""
from __future__ import annotations

import mmap
import os
import re
import threading
import xml.etree.ElementTree as ElementTree
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

## The number of molprop files of which the places of the compounds are kept
MAX_FILES = 4

## The start of the element of a compound
_START = b"<molecule"

## The end of the element of a compound
_END = b"</molecule>"

## What follows the name of the element in a tag
_AFTER_NAME = b" \t\r\n/>"

## The tag that starts the element of a compound, with its attributes
_MOLECULE_TAG = re.compile(rb"<molecule(?=[\s/>])(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")

## The tag with the names of a compound, with its attributes
_MOLINFO_TAG = re.compile(rb"<molinfo(?=[\s/>])(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")

## The XML declaration, which tells the encoding of the file
_DECLARATION = re.compile(rb"\s*<\?xml(?:[^?]|\?(?!>))*\?>")

## The encodings in which a tag is the same bytes as in ASCII
_ENCODING = re.compile(rb"encoding\s*=\s*[\"'](?:utf-8|us-ascii|ascii|iso-8859-\d+|latin-?1|"
                       rb"windows-125\d|cp125\d)[\"']", re.IGNORECASE)

## The longest tag of a compound that is taken for one, in bytes
_MAX_TAG = 65536

## The most bytes before the first compound and after the last one of a
## file of which a part is written as a file of its own, see extract()
_MAX_AROUND = 1 << 20


@dataclass
class _Index:
    """!
    @brief The places of the compounds in a molprop file.
    """
    ## The XML declaration of the file, empty if it has none
    declaration: bytes = b""
    ## For each name and IUPAC name the places of the elements of the
    ## compounds with it, in the order of the file: the first byte and the
    ## one after the last
    places: Dict[str, List[Tuple[int, int]]] = field(default_factory=dict)
    ## Where the first compound starts: up to there the file has what comes
    ## before the compounds, such as the start of the element that holds them
    first: int = 0
    ## Where the last compound ends: from there the file has what comes
    ## after the compounds
    last: int = 0


## The files of which the places are known, by path, size, time of the last
## change and inode, the last used one last. None for a file that cannot be
## treated like this.
_KNOWN: "OrderedDict[Tuple[str, int, int, int], Optional[_Index]]" = OrderedDict()

## Held to look at _KNOWN and to change it
_LOCK = threading.Lock()

## Held while a file is searched, such that two requests for the same file
## do not both search it
_SEARCH = threading.Lock()


def _names(declaration: bytes, tag: bytes, info: Optional[bytes]) -> List[str]:
    """!
    @brief The names of a compound, from its tags.
    @param declaration The XML declaration of the file.
    @param tag         The tag that starts the element of the compound.
    @param info        The tag with its other names, None if it has none.
    @return The name and the IUPAC name, without those that it does not have.
    @throws ElementTree.ParseError if the tags are not XML.
    """
    text = declaration + (tag if not tag.endswith(b"/>") else tag[:-2] + b">")
    if info is not None:
        text += info if info.endswith(b"/>") else info + b"</molinfo>"
    molecule = ElementTree.fromstring(text + _END)
    found = molecule.find("molinfo")
    names = [molecule.get("molname"), found.get("iupac") if found is not None else None]
    return [name for name in dict.fromkeys(names) if name]


def _search(path: str) -> Optional[_Index]:
    """!
    @brief Find the compounds of a molprop file.
    @param path The file.
    @return The places, None if the file cannot be treated like this.
    @throws OSError if the file cannot be read.
    """
    index = _Index()
    with open(path, "rb") as handle:
        try:
            content = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:
            # An empty file
            return None
        with content:
            declared = _DECLARATION.match(content, 0, min(len(content), 1024))
            if declared is not None:
                index.declaration = declared.group(0).strip()
                if b"encoding" in index.declaration \
                        and _ENCODING.search(index.declaration) is None:
                    return None
            elif content[:2] in (b"\xff\xfe", b"\xfe\xff"):
                # UTF-16
                return None
            # A comment or character data could hold what looks like a tag
            if content.find(b"<!--") >= 0 or content.find(b"<![CDATA[") >= 0:
                return None
            position = 0
            while True:
                start = content.find(_START, position)
                if start < 0:
                    break
                position = start + len(_START)
                if content[position:position + 1] not in _AFTER_NAME:
                    # Another element, such as the one that holds the compounds
                    continue
                tag = _MOLECULE_TAG.match(content, start, min(len(content), start + _MAX_TAG))
                if tag is None:
                    return None
                position = tag.end()
                if tag.group(0).endswith(b"/>"):
                    # A compound without anything
                    continue
                end = content.find(_END, position)
                if end < 0:
                    return None
                # A compound does not hold another one
                inner = content.find(_START, position, end)
                if inner >= 0 and content[inner + len(_START):inner + len(_START) + 1] \
                        in _AFTER_NAME:
                    return None
                where = content.find(b"<molinfo", position, end)
                info = None
                if where >= 0:
                    info = _MOLINFO_TAG.match(content, where, min(end, where + _MAX_TAG))
                end += len(_END)
                try:
                    names = _names(index.declaration, tag.group(0),
                                   info.group(0) if info is not None else None)
                except ElementTree.ParseError:
                    return None
                for name in names:
                    index.places.setdefault(name, []).append((start, end))
                if not index.last:
                    index.first = start
                index.last = end
                position = end
    return index if index.places else None


def _index(path: str) -> Optional[_Index]:
    """!
    @brief The places of the compounds of a molprop file, which are found
    the first time that they are asked for and kept for the next time.
    @param path The file.
    @return The places, None if the file cannot be treated like this.
    @throws OSError if the file cannot be read.
    """
    status = os.stat(path)
    key = (path, status.st_size, status.st_mtime_ns, status.st_ino)
    with _SEARCH:
        with _LOCK:
            if key in _KNOWN:
                _KNOWN.move_to_end(key)
                return _KNOWN[key]
        index = _search(path)
        with _LOCK:
            _KNOWN[key] = index
            while len(_KNOWN) > MAX_FILES:
                _KNOWN.popitem(last=False)
    return index


def forget() -> None:
    """!
    @brief Forget the places of the compounds of all files.
    """
    with _LOCK:
        _KNOWN.clear()


def molecules(path: "os.PathLike[str]", name: str) -> Optional[List[ElementTree.Element]]:
    """!
    @brief The compounds with a name in a molprop file, of which only the
    parts with these compounds are read.
    @param path The molprop file.
    @param name The name or the IUPAC name of the compounds.
    @return The elements of the compounds with that name, in the order of
    the file, empty if there is none. None if the file cannot be read in
    parts: then it is to be read as a whole.
    @throws OSError if the file cannot be read.
    """
    filename = os.fspath(path)
    index = _index(filename)
    if index is None:
        return None
    found = []
    with open(filename, "rb") as handle:
        for start, end in index.places.get(name, []):
            handle.seek(start)
            try:
                found.append(ElementTree.fromstring(index.declaration + handle.read(end - start)))
            except ElementTree.ParseError:
                # Not an element by itself, for one with a namespace of the
                # file or if the file changed
                return None
    return found


def extract(path: "os.PathLike[str]", name: str) -> Optional[bytes]:
    """!
    @brief A molprop file with only the compounds with a name, for a
    program that would read the whole file to find them.
    @param path The molprop file.
    @param name The name or the IUPAC name of the compounds.
    @return The content of a molprop file with the compounds with that
    name, in the order and the encoding of the file, and with what the
    file has before and after its compounds. None if the file has no such
    compound or cannot be read in parts: then the whole file is to be used.
    @throws OSError if the file cannot be read.
    """
    filename = os.fspath(path)
    index = _index(filename)
    if index is None or name not in index.places:
        return None
    with open(filename, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if index.first > _MAX_AROUND or not 0 <= size - index.last <= _MAX_AROUND:
            return None
        parts = [handle.read(index.first)]
        for start, end in index.places[name]:
            handle.seek(start)
            parts.append(handle.read(end - start))
            parts.append(b"\n")
        handle.seek(index.last)
        parts.append(handle.read())
    content = b"".join(parts)
    try:
        # What was put together has to be a file like the whole one
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError:
        return None
    return content if len(root.findall("molecule")) == len(index.places[name]) else None
