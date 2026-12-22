"""Safe display of text that came from a file, for the screen and for Markdown reports."""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

BUSINESS_ZONE = ZoneInfo("Asia/Kolkata")
_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~$:&])")


def esc(text: str) -> str:
    """Show headings and names literally, never as Markdown, HTML or links."""
    return _MARKDOWN.sub(r"\\\1", " ".join(text.split()))


def local_time(moment: datetime) -> str:
    return moment.astimezone(BUSINESS_ZONE).strftime("%d %b %Y, %H:%M IST")


_DOCUMENT = re.compile(r"([\\`*_\[\]<>#|~$&!@])")


def esc_document(text: str) -> str:
    """Like esc, but lighter, so an exported report also reads well as plain text."""
    text = _DOCUMENT.sub(r"\\\1", " ".join(text.split()))
    text = re.sub(r"(?i)(https?|ftp):", r"\1\\:", text)
    text = re.sub(r"(?i)\bwww\.", r"www\\.", text)
    # At the start of an item these would begin a list.
    return re.sub(r"^(\d+)([.)])|^([-+=])", lambda m: f"{m[1] or ''}\\{m[2] or m[3]}", text)
