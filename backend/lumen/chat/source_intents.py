"""Deterministic routing for explicit source-management commands."""

from __future__ import annotations

import re
from typing import Literal

SourceIntent = Literal[
    "add", "add_website", "create_folder", "delete", "update", "older_files", "all_sources"
]

_ADD = re.compile(r"^(?:please\s+)?(?:add sources?|add files?|upload sources?)[.! ]*$", re.I)
_WEBSITE = re.compile(r"^add (?:a )?website\s+(\S+?)[.! ]*$", re.I)
_FOLDER = re.compile(r"^create folder\s+(.+?)[.! ]*$", re.I)
_DELETE = re.compile(
    r"^(?:delete sources?|remove folder|i want to delete some sources)[.! ]*$", re.I
)
_UPDATE = re.compile(r"^(?:update source|modify source|replace source)[.! ]*$", re.I)
_OLDER = re.compile(r"^(?:show\s+)?(?:older|archived)\s+files[.! ]*$", re.I)
_ALL_SOURCES = re.compile(
    r"^(?:show\s+all\s+sources|list\s+sources|show\s+all\s+documents|show\s+all\s+files)[.! ]*$",
    re.I,
)


def match_source_intent(text: str) -> tuple[SourceIntent, str | None] | None:
    """Match only explicit commands; questions and ordinary chat remain untouched."""
    command = " ".join(text.split())
    if _ADD.fullmatch(command):
        return "add", None
    website = _WEBSITE.fullmatch(command)
    if website:
        return "add_website", website.group(1)
    folder = _FOLDER.fullmatch(command)
    if folder:
        return "create_folder", folder.group(1).strip()
    if _DELETE.fullmatch(command):
        return "delete", None
    if _UPDATE.fullmatch(command):
        return "update", None
    if _OLDER.fullmatch(command):
        return "older_files", None
    if _ALL_SOURCES.fullmatch(command):
        return "all_sources", None
    return None
