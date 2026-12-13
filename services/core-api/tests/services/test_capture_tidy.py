"""Tests for the by-rule tidy of page transcriptions."""

import random
import re

import pytest

from app.services.capture.tidy import (
    TidyResult,
    empty_tidy,
    page_tidy,
    tidy_transcription,
)


def test_wrapped_lines_are_joined_with_a_single_space() -> None:
    page = "We went down to the\nriver every   summer\n  and swam."

    assert (
        tidy_transcription([page])
        == "We went down to the river every   summer and swam."
    )


def test_hyphen_split_word_is_rejoined() -> None:
    page = "She was a won-\nderful cook and kept a gar-\nden."

    assert tidy_transcription([page]) == "She was a wonderful cook and kept a garden."


def test_real_hyphens_are_kept() -> None:
    cases = {
        # uppercase start: a real hyphen (a compound name)
        "He met Anne-\nMarie there.": "He met Anne- Marie there.",
        # spaced dash
        "It was late -\nso we left.": "It was late - so we left.",
        # hyphen inside a line
        "her mother-in-law\nlived near.": "her mother-in-law lived near.",
        # a digit start
        "page 1-\n2 of the book": "page 1- 2 of the book",
    }
    for page, expected in cases.items():
        assert tidy_transcription([page]) == expected


def test_blank_line_paragraphs_are_kept_and_runs_collapsed() -> None:
    page = "First para\nwrapped.\n\n\n\nSecond para.\n   \nThird."

    assert tidy_transcription([page]) == "First para wrapped.\n\nSecond para.\n\nThird."


def test_unclear_marks_are_kept_verbatim() -> None:
    page = "We moved to [unclear] in 1952,\nnear [unclear]."

    assert (
        tidy_transcription([page]) == "We moved to [unclear] in 1952, near [unclear]."
    )


def test_unclear_mark_is_not_escaped_even_at_paragraph_start() -> None:
    assert tidy_transcription(["[unclear] was his name."]) == "[unclear] was his name."
    assert tidy_transcription(["see ![unclear] here"]) == "see ![unclear] here"


def test_pages_are_joined_by_a_blank_line_in_order() -> None:
    out = tidy_transcription(["Page one.", "Page two\nruns on.", "Page three."])

    assert out == "Page one.\n\nPage two runs on.\n\nPage three."


def test_a_paragraph_is_not_joined_across_pages() -> None:
    assert tidy_transcription(["ends mid-", "dle starts"]) == "ends mid-\n\ndle starts"


def test_surrounding_whitespace_is_stripped_and_empty_pages_skipped() -> None:
    out = tidy_transcription(["  \n First \n\n", "", "   \n\t", "\nSecond\n"])

    assert out == "First\n\nSecond"


def test_no_pages_or_only_empty_pages_give_empty_text() -> None:
    assert tidy_transcription([]) == ""
    assert tidy_transcription(["", " \n "]) == ""


def test_crlf_line_endings_are_treated_as_newlines() -> None:
    assert tidy_transcription(["a\r\nb\r\n\r\nc"]) == "a b\n\nc"


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("# Not a heading", r"\# Not a heading"),
        ("> Not a quote", r"\> Not a quote"),
        ("- not a list", r"\- not a list"),
        ("+ not a list", r"\+ not a list"),
        ("* not a list", r"\* not a list"),
        ("---", r"\---"),
        ("***", r"\*\*\*"),
        ("1. not a list", r"1\. not a list"),
        ("12) not a list", r"12\) not a list"),
        ("a *star* and _under_", r"a \*star\* and \_under\_"),
        ("a `code` span", r"a \`code\` span"),
        ("```\nfence\n```", r"\`\`\` fence \`\`\`"),
        (
            "a <b>tag</b> and <https://x.example>",
            r"a \<b>tag\</b> and \<https://x.example>",
        ),
        ("a [link](http://x.example) here", r"a [link]\(http://x.example) here"),
        ("a ![pic](http://x.example/p.png)", r"a !\[pic]\(http://x.example/p.png)"),
        ("a [unclear](x) mark", r"a [unclear]\(x) mark"),
        ("[ref]: http://x.example", r"[ref]\: http://x.example"),
        ("fish &amp; chips &#169;", r"fish \&amp; chips \&#169;"),
        ("~~gone~~", r"\~\~gone\~\~"),
        (r"a back\slash and \*", r"a back\\slash and \\\*"),
    ],
)
def test_markdown_controls_are_escaped_as_plain_text(page: str, expected: str) -> None:
    assert tidy_transcription([page]) == expected


def test_mid_paragraph_markers_need_no_escape_after_lines_are_joined() -> None:
    # Lines are joined first, so a "#" or "-" that began a wrapped line is now
    # mid-paragraph and cannot start a block.
    assert (
        tidy_transcription(["costs\n# 5 each\n- or more"]) == "costs # 5 each - or more"
    )


def test_ordinary_text_is_untouched() -> None:
    page = 'Grandpa\'s farm (1948), Ruth & Sam: 3 cows, 2 pigs; "the best"!'

    assert tidy_transcription([page]) == page


@pytest.mark.asyncio
async def test_page_tidy_wraps_tidy_transcription_with_no_usage() -> None:
    result = await page_tidy(["a\nb", "c"])

    assert result == TidyResult(text="a b\n\nc", usage=[])
    assert result.usage == []


@pytest.mark.asyncio
async def test_empty_tidy_returns_empty_text_and_no_usage() -> None:
    result = await empty_tidy(["something", "else"])

    assert result.text == ""
    assert result.usage == []


def test_tidy_result_usage_defaults_are_not_shared() -> None:
    first, second = TidyResult(text="a"), TidyResult(text="b")

    assert first.usage is not second.usage


# --- Property test (hypothesis is not a dependency: seeded randomised cases) ---

_VOCAB = [
    "grandma", "river", "Sunday", "Anne-Marie", "co-op", "well-known", "-", "--", "—",
    "[unclear]", "#1", "*bold*", "_it_", "`x`", "<b>", "[a](b)", "![i](j)", "&amp;",
    "1.", "2)", ">", "+", "~", "a\\b", "it's", "1952,", "(maybe)", "Zoë", "café",
]  # fmt: skip
_SPLITTABLE = ["wonderful", "garden", "remember", "neighbour", "afternoon"]


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text, flags=re.DOTALL)


def _make_paragraph(rng: random.Random) -> tuple[str, list[str]]:
    """A wrapped paragraph and the words it should keep, in order."""
    words: list[str] = []
    pieces: list[tuple[str, str]] = []  # (text, separator after)
    for _ in range(rng.randint(1, 25)):
        if rng.random() < 0.2:
            word = rng.choice(_SPLITTABLE)
            cut = rng.randint(2, len(word) - 2)
            words.append(word)
            pieces.append((word[:cut] + "-", "\n"))
            pieces.append((word[cut:], rng.choice([" ", "\n"])))
        else:
            word = rng.choice(_VOCAB)
            words.append(word)
            pieces.append((word, rng.choice([" ", " ", "\n", "\n  "])))
    text = "".join(piece + sep for piece, sep in pieces).rstrip()
    return text, words


def test_no_word_changes_apart_from_rejoined_hyphenations() -> None:
    rng = random.Random(20261207)
    for _ in range(300):
        pages: list[str] = []
        expected: list[str] = []
        for _page in range(rng.randint(0, 4)):
            paragraphs = []
            for _para in range(rng.randint(0, 4)):
                text, words = _make_paragraph(rng)
                paragraphs.append(text)
                expected.extend(words)
            pages.append(
                rng.choice(["", "\n", "  "])
                + ("\n" * rng.randint(2, 4)).join(paragraphs)
            )

        out = tidy_transcription(pages)

        assert sorted(_unescape(out).split()) == sorted(expected)
        assert "\n\n\n" not in out
        assert out == out.strip()
