"""Tests for the reading of web pages into a tree."""

from arip.core.web_page import read_tree


def test_the_place_of_each_text_is_kept() -> None:
    """Text after an element must not move into it."""
    # A paragraph with two inner elements.
    paragraph = read_tree("<p>One<br>Two <b>three</b> four</p>").find("p")
    assert paragraph is not None
    # "br" has no end tag, and the words after it are still in the paragraph.
    assert "".join(paragraph.itertext()) == "OneTwo three four"
    assert paragraph[0].tail == "Two "


def test_mistakes_of_a_page_are_accepted() -> None:
    """A missing or a needless end tag must not lose text."""
    # "p" is never closed, and "i" was never opened.
    page = read_tree("<div><p>One</div></i><p>Two</p>")
    assert "".join(page.itertext()) == "OneTwo"
    # The open "p" ends together with its "div".
    assert [element.tag for element in page] == ["div", "p"]


def test_program_code_is_not_text() -> None:
    """A visitor never sees scripts and styles."""
    # Only the first part is text.
    page = read_tree("<p>One</p><script>var a = 1;</script><style>p {}</style>")
    assert "".join(page.itertext()) == "One"
