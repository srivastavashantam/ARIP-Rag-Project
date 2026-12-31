"""Tests for the sections and for the comparison with the original."""

from arip.parsing.blocks import Block, build_sections, clean_lines, picture
from arip.parsing.compare import compare_text


def test_paragraphs_are_joined_below_their_label() -> None:
    """A paragraph without a label belongs to the label above it."""
    # One heading, two labels and a paragraph without a label.
    blocks = [
        Block("General", heading="General"),
        Block("(a) One.", printed=["(a)"]),
        Block("More words."),
        Block("(b) Two.", printed=["(b)"]),
    ]
    sections, problems = build_sections(blocks)  # The function that is tested
    # The first label joins its heading.
    assert [(part.label, part.text) for part in sections] == [
        ("(a)", "General\n(a) One.\nMore words."),
        ("(b)", "(b) Two."),
    ]
    assert {part.title for part in sections} == {"General"}
    assert problems == []  # Every label is certain


def test_a_detached_paragraph_gets_no_label() -> None:
    """A new definition must not be cited with the label above it."""
    # "detached" means that the place of the paragraph is not known.
    blocks = [Block("(a) One.", printed=["(a)"]), Block("*Night* means", detached=True)]
    assert [part.label for part in build_sections(blocks)[0]] == ["(a)", ""]


def test_the_explanation_stays_apart_from_the_rule() -> None:
    """Only the rule is binding, so both kinds are never in one section."""
    # The explanation, the rule and the signature.
    blocks = [Block("Why.", "preamble", heading="Why"), Block("You must."), Block("Signed", "note")]
    sections, _ = build_sections(blocks)  # The function that is tested
    assert [part.kind for part in sections] == ["preamble", "text", "note"]
    assert sections[1].title == ""  # The heading of the explanation is not used


def test_uncertain_labels_are_reported() -> None:
    """A person must check them before they are cited."""
    # "(c)" without "(a)" and "(b)".
    _, problems = build_sections([Block("(c) Three.", printed=["(c)"])])
    assert problems == ["The parents of these labels are not certain: (c)"]


def test_clean_lines_and_picture() -> None:
    """Spaces are tidied, and a picture is visible for the reader."""
    assert clean_lines("  One\u00a0 word \n\n two ") == "One word\ntwo"
    assert picture("/graphics/er26.gif") == "[Picture: er26.gif]"


def test_equal_texts_have_no_difference() -> None:
    """Spaces, table lines and marks of pictures do not count."""
    assert compare_text("One rule.  Two rules.", ["One | rule. [Picture: a]", "Two rules."]) == []


def test_every_kind_of_difference_is_found() -> None:
    """Lost words, added words and a wrong order must all be reported."""
    assert compare_text("One. Two. Three.", ["One.", "Three."]) == ["Missing after reading: Two."]
    assert compare_text("One. Two.", ["One."]) == ["Missing after reading: Two."]
    assert "Not in the original" in compare_text("One.", ["One.", "Four."])[0]
    # The words are all there, but in another order.
    assert compare_text("One. Two.", ["Two.", "One."]) != []
