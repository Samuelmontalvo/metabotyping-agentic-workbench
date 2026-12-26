"""Human status from a repository species field, shared by the live-source readers."""

from __future__ import annotations

import re
from typing import Any

_HUMAN_NAME = re.compile(r"(?:human|homo sapiens)(?:\s*\((?:human|homo sapiens)\))?", re.IGNORECASE)
_HUMAN_MENTION = re.compile(r"human|\bhomo\b|sapien", re.IGNORECASE)
_SEPARATOR = re.compile(r"[;,+/|&]|\band\b", re.IGNORECASE)
# What repositories store when nobody named a species.
_UNSTATED = {
    "",
    "-",
    "n/a",
    "na",
    "none",
    "unknown",
    "unspecified",
    "not_reported",
    "not_available",
    "not_applicable",
    "mixed",
    "various",
}


def human_status_from_species(species: Any) -> bool | None:
    """Return whether the listed species document human participants.

    ``True`` when every listed species is human and ``False`` when none is.
    ``None`` when no species is stated, or when human is listed with another
    organism or only as part of a name ("Human gut microbiome"): the field then
    does not say whether samples came from people, so a reviewer has to.
    """

    text = str(species or "").strip()
    if text.lower().replace(" ", "_") in _UNSTATED:
        return None
    names = [name.strip() for name in _SEPARATOR.split(text) if name.strip()]
    if names and all(_HUMAN_NAME.fullmatch(name) for name in names):
        return True
    if not names or _HUMAN_MENTION.search(text):
        return None
    return False
