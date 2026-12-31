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


def test_a_figure_does_not_join_the_next_label() -> None:
    """The figure of (a)(1) must not be cited as (a)(2). AD 2023-23-08 had this mistake."""
    caption = "Figure 1 to Paragraph (a)(1)-Inspection Time"  # It names its own paragraph
    # The figure stands between two paragraphs of one list.
    blocks = [
        Block("(a) Inspections", heading="Inspections", printed=["(a)"]),
        Block("(1) For Group 1.", printed=["(1)"]),
        Block(caption, heading=caption),
        Block("[Picture: ER01DE23.000]"),
        Block("(2) For Group 2.", printed=["(2)"]),
    ]
    sections, _ = build_sections(blocks)  # The function that is tested
    # The figure is a section of its own, and "(2)" has the title of its list again.
    assert [(part.label, part.title, part.text) for part in sections] == [
        ("(a)", "Inspections", "(a) Inspections"),
        ("(a)(1)", "Inspections", "(1) For Group 1."),
        ("", caption, f"{caption}\n[Picture: ER01DE23.000]"),
        ("(a)(2)", "Inspections", "(2) For Group 2."),
    ]


def test_a_figure_does_not_start_a_new_list() -> None:
    """A second "(a)" after a figure is not certain. After a heading it would be."""
    # The figure stands inside the list, so its numbering does not start again.
    blocks = [
        Block("(a) One.", printed=["(a)"]),
        Block("(b) Two.", printed=["(b)"]),
        Block("Table 1-Limits", heading="Table 1-Limits"),
        Block("A | B"),
        Block("(a) Again.", printed=["(a)"]),
    ]
    sections, problems = build_sections(blocks)  # The function that is tested
    assert [part.label for part in sections] == ["(a)", "(b)", "", "?(a)"]
    assert len(problems) == 1  # A person must check this label


def test_a_table_title_directly_above_a_list_is_a_heading() -> None:
    """In Appendix C to Part 121, the list itself is the content of "Table 1"."""
    # No picture and no table stands between the title and the first label.
    blocks = [
        Block("Table 1-Limits", heading="Table 1-Limits"),
        Block("(a) One.", printed=["(a)"]),
        Block("(b) Two.", printed=["(b)"]),
    ]
    sections, _ = build_sections(blocks)  # The function that is tested
    assert [(part.label, part.title) for part in sections] == [
        ("(a)", "Table 1-Limits"),
        ("(b)", "Table 1-Limits"),
    ]


def test_words_inside_a_list_do_not_join_the_next_label() -> None:
    """The table of (a) must not be cited as (b). 14 CFR 93.123 has this form."""
    # The heading and the table belong to the paragraph above them.
    blocks = [
        Block("(a) The limits are:", printed=["(a)"]),
        Block("Operations per Hour", heading="Operations per Hour"),
        Block("Air carriers | 48"),
        Block("(b) Exceptions.", printed=["(b)"]),
    ]
    # The label and the text of each section.
    parts = [(part.label, part.text) for part in build_sections(blocks)[0]]
    assert parts == [
        ("(a)", "(a) The limits are:"),
        ("", "Operations per Hour\nAir carriers | 48"),
        ("(b)", "(b) Exceptions."),
    ]


def test_an_introduction_joins_the_first_label() -> None:
    """Words between a heading and the first label of its list lead to this label."""
    # The second list starts again below its own heading.
    blocks = [
        Block("One", heading="One"),
        Block("Do this:"),
        Block("(a) First.", printed=["(a)"]),
        Block("Two", heading="Two"),
        Block("Do that:"),
        Block("(a) First.", printed=["(a)"]),
    ]
    # Each introduction stays with its list.
    parts = [(part.label, part.text) for part in build_sections(blocks)[0]]
    assert parts == [("(a)", "One\nDo this:\n(a) First."), ("(a)", "Two\nDo that:\n(a) First.")]


def test_a_heading_directly_above_a_label_joins_it() -> None:
    """Old directives have a heading between (a) and (b) that belongs to (b)."""
    # Nothing stands between the heading and its label.
    blocks = [
        Block("(a) One.", printed=["(a)"]),
        Block("Checks", heading="Checks"),
        Block("(b) Two.", printed=["(b)"]),
    ]
    # The label and the text of each section.
    parts = [(part.label, part.text) for part in build_sections(blocks)[0]]
    assert parts == [("(a)", "(a) One."), ("(b)", "Checks\n(b) Two.")]


def test_a_title_joins_a_list_that_does_not_start_with_its_first_label() -> None:
    """Article 6 of the EASA air operations rules starts with paragraph 2."""
    # No label stands above the title, so no list can go on.
    blocks = [
        Block("Article 6", heading="Article 6"),
        Block("Regulation (EU) 2025/133"),
        Block("2. By way of derogation", printed=["=2."]),
    ]
    assert [part.label for part in build_sections(blocks)[0]] == ["2."]


def test_a_table_of_contents_is_not_a_figure() -> None:
    """Only a caption with a number, such as "Table 2", is left out of later titles."""
    # The words "Table of Contents" are an ordinary heading.
    blocks = [
        Block("Table of Contents", heading="Table of Contents"),
        Block("Pages"),
        Block("(a) One.", printed=["(a)"]),
        Block("(b) Two.", printed=["(b)"]),
    ]
    assert {part.title for part in build_sections(blocks)[0]} == {"Table of Contents"}


def test_a_footnote_does_not_remove_the_title() -> None:
    """After a footnote, the rule goes on below the same heading. AD 2026-13-13 shows it."""
    # The footnote stands between two paragraphs of the rule.
    blocks = [
        Block("(a) Definitions", heading="Definitions", printed=["(a)"]),
        Block("1 See the notice.", "note"),
        Block("(1) A term.", printed=["(1)"]),
    ]
    # The label and the title of each section.
    parts = [(part.label, part.title) for part in build_sections(blocks)[0]]
    assert parts == [("(a)", "Definitions"), ("", ""), ("(a)(1)", "Definitions")]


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
