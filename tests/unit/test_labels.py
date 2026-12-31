"""Tests for the paragraph labels. A wrong label would be a wrong citation."""

import pytest

from arip.parsing.labels import build_labels, find_printed, starts_list


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(a) The operator must", ["(a)"]),
        ("(a)(1) The operator must", ["(a)", "(1)"]),
        ("(a) *General.* (1) The operator", ["(a)", "(1)"]),  # Behind a heading
        ("(b)-(d) [Reserved]", ["(b)", "to(d)"]),  # Three paragraphs in one line
        ("The operator (a) must", []),  # Not at the start
        ("3.5 hours are enough", []),  # A number is not a label
        ("a. The operator must", []),  # This form is not used in sections
    ],
)
def test_find_printed(text: str, expected: list[str]) -> None:
    """Only labels at the start of a paragraph count."""
    assert find_printed(text) == expected


def test_labels_with_dots_must_be_allowed() -> None:
    """Appendices use "a." and complete labels such as "2.4.1"."""
    assert find_printed("a. The operator", dots=True) == ["a."]
    # "=" says that the label needs no parents.
    assert find_printed("2.4.1 The operator", dots=True) == ["=2.4.1"]


def labels(*printed: str) -> list[str]:
    """Build the labels of paragraphs that have one label each."""
    # An empty text means a paragraph without a label.
    return build_labels([[label] if label else [] for label in printed])


def test_parents_are_added() -> None:
    """The inner list ends when the outer list goes on."""
    assert labels("(a)", "(1)", "(i)", "(ii)", "(2)", "(b)") == [
        "(a)",
        "(a)(1)",
        "(a)(1)(i)",
        "(a)(1)(ii)",
        "(a)(2)",
        "(b)",
    ]


def test_i_is_a_letter_after_h() -> None:
    """The next label "(j)" shows that "(i)" is a letter."""
    assert labels(*"(a) (b) (c) (d) (e) (f) (g) (h) (i) (j)".split())[-2:] == ["(i)", "(j)"]


def test_i_is_a_roman_number_after_h() -> None:
    """The next label "(ii)" shows that "(i)" is a Roman number."""
    # The list in Roman numbers stands inside "(h)".
    result = labels(*"(a) (b) (c) (d) (e) (f) (g) (h) (i) (ii) (i)".split())
    # The last one is the letter, because nothing follows.
    assert result[-3:] == ["(h)(i)", "(h)(ii)", "(i)"]


def test_a_missing_label_is_marked() -> None:
    """After a gap, the place is not certain. The "?" must warn the reader."""
    assert labels("(a)", "(c)") == ["(a)", "?(c)"]


def test_a_paragraph_without_label_stays_empty() -> None:
    """Its text must not get the label of another paragraph."""
    assert labels("(a)", "", "(b)") == ["(a)", "", "(b)"]


def test_a_range_moves_the_list_forward() -> None:
    """After "(b)-(d) [Reserved]", the label "(e)" is the next one."""
    assert build_labels([["(a)"], ["(b)", "to(d)"], ["(e)"]]) == ["(a)", "(b)", "(e)"]


def test_a_heading_allows_a_new_list() -> None:
    """Without a heading, a second "(a)" is not certain."""
    printed = [["(a)"], ["(b)"], ["(a)"]]  # The third label starts again
    assert build_labels(printed, restarts={2})[-1] == "(a)"
    assert build_labels(printed)[-1] == "?(a)"


def test_the_first_label_of_a_list_is_found() -> None:
    """Only the last part of a label counts."""
    # "=(b)(1)" is a full label of an EASA rule.
    assert all(map(starts_list, ["(a)", "1.", "(A)", "(i)", "=(b)(1)"]))
    # These labels go on with a list. In "=(a)(2)", only the parent is a first label.
    assert not any(map(starts_list, ["(b)", "2.", "(ii)", "=(a)(2)"]))
