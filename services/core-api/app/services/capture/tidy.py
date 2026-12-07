"""Tidy a page transcription into a draft body, by rule and without a model.

``tidy_transcription`` is pure. It joins the lines of a paragraph, rejoins a
word that was hyphen-split at a line end, keeps blank-line paragraphs and
``[unclear]`` marks, and changes no word. The result is escaped so Markdown
renders it as plain text. See the ``page-to-story`` OpenSpec change (design D3
and D7).

The strategy types let ``make_draft`` take the tidy step as a parameter: pages
use ``page_tidy`` (this module's rules, no usage), and other capture kinds
supply a model-backed strategy that reports usage.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from ..ai_usage import UsageRecord

_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")

# Characters escaped wherever they appear. Backslash comes first in the class
# so a literal backslash survives as ``\\`` rather than escaping what follows.
_ALWAYS_ESCAPED = re.compile(r"[\\*_`<~]")
# An entity such as ``&amp;`` or ``&#169;`` would render as another character.
_ENTITY = re.compile(r"&(?=#?\w+;)")
# ``](`` completes a link or image; escape the ``(``.
_LINK_OPEN = re.compile(r"(?<=\])\(")
# ``![`` starts an image. ``![unclear]`` that is not followed by ``(`` or ``[``
# renders literally, so it is left alone to keep the mark verbatim.
_IMAGE_OPEN = re.compile(r"(?<=!)\[(?!unclear\](?![(\[]))")
# A paragraph that is a link reference definition (``[text]: url``) would
# vanish from the page; escape the colon.
_DEFINITION = re.compile(r"^(\[[^\]]*\]):")
# Characters that begin a heading, quote, list item or rule at paragraph start.
# (``*`` is always escaped.)
_BLOCK_START = re.compile(r"^[#>+\-]")
# ``1.`` and ``1)`` begin an ordered list.
_ORDERED_MARKER = re.compile(r"^(\d{1,9})([.)])")


@dataclass(frozen=True)
class TidyResult:
    """A draft body and the usage of any model calls that produced it."""

    text: str
    usage: list[UsageRecord] = field(default_factory=list)


class TidyStrategy(Protocol):
    """Turns a capture's derived texts, in order, into a draft body."""

    async def __call__(self, texts: list[str]) -> TidyResult: ...


def _join_lines(lines: Sequence[str]) -> str:
    """Join wrapped lines with a space, rejoining hyphen-split words."""
    joined = ""
    for line in lines:
        if not joined:
            joined = line
        elif (
            len(joined) >= 2
            and joined[-1] == "-"
            and joined[-2].isalpha()
            and line[0].islower()
        ):
            joined = joined[:-1] + line
        else:
            joined = f"{joined} {line}"
    return joined


def _escape_paragraph(paragraph: str) -> str:
    """Backslash-escape Markdown syntax so the paragraph renders literally."""
    text = _ALWAYS_ESCAPED.sub(lambda m: "\\" + m.group(0), paragraph)
    text = _ENTITY.sub(r"\\&", text)
    text = _LINK_OPEN.sub(r"\\(", text)
    text = _IMAGE_OPEN.sub(r"\\[", text)
    text = _DEFINITION.sub(r"\1\\:", text)
    ordered = _ORDERED_MARKER.match(text)
    if ordered:
        return f"{ordered.group(1)}\\{ordered.group(2)}{text[ordered.end() :]}"
    if _BLOCK_START.match(text):
        return "\\" + text
    return text


def tidy_transcription(pages: list[str]) -> str:
    """Return the pages' text as one escaped, tidied Markdown body.

    Pages are joined in order with a blank line. Empty pages add nothing.
    """
    paragraphs: list[str] = []
    for page in pages:
        stripped = page.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not stripped:
            continue
        for block in _PARAGRAPH_BREAK.split(stripped):
            lines = [line.strip() for line in block.split("\n")]
            lines = [line for line in lines if line]
            if lines:
                paragraphs.append(_escape_paragraph(_join_lines(lines)))
    return "\n\n".join(paragraphs)


async def page_tidy(texts: list[str]) -> TidyResult:
    """The page strategy: ``tidy_transcription``, with no model usage."""
    return TidyResult(text=tidy_transcription(texts))


async def empty_tidy(texts: list[str]) -> TidyResult:
    """The strategy for a capture turned into a draft without reading."""
    return TidyResult(text="")
