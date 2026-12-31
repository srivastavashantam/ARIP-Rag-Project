"""Tests for the reading of PDF files."""

from pathlib import Path

import pytest
from conftest import PdfMaker

from arip.core.exceptions import ParsingError
from arip.parsing.pdf import read_pages

LONG = "The operator must keep a record of each maintenance task."  # More than 30 letters


def test_each_page_is_one_section(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """A citation needs the number of the page, counted from 1."""
    # Two pages with enough letters.
    path = make_pdf(tmp_path / "car.pdf", [f"First page.\n{LONG}", f"Second page. {LONG}"])
    sections, problems = read_pages(path)  # The function that is tested
    assert [section.page for section in sections] == [1, 2]
    # Two lines of the file stay two lines.
    assert sections[0].text == f"First page.\n{LONG}"
    assert problems == []  # Nothing to check


def test_a_chapter_lasts_until_the_next_one(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """The bookmarks give the title of the chapter."""
    # The pages 2 and 4 have a bookmark.
    path = make_pdf(tmp_path / "book.pdf", [LONG] * 4, {1: "Chapter 1", 3: "Chapter 2"})
    titles = [section.title for section in read_pages(path)[0]]  # One title for each page
    # The first page stands before the first chapter.
    assert titles == ["", "Chapter 1", "Chapter 1", "Chapter 2"]


def test_a_page_without_text_is_reported(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """Such a page can be a scan. It must not be lost silently."""
    # The second page is empty, and the third has only a few letters.
    path = make_pdf(tmp_path / "scan.pdf", [LONG, "", "Page 3"])
    sections, problems = read_pages(path)  # The function that is tested
    # The few words of page 3 are kept, but the page is reported.
    assert [section.page for section in sections] == [1, 3]
    assert problems == ["2 of 3 pages have little or no text: 2, 3"]


def test_a_damaged_file_is_an_error(tmp_path: Path) -> None:
    """An error page with the name of a PDF file must not become an empty document."""
    path = tmp_path / "bad.pdf"  # The name is right, but the content is not
    path.write_text("<html>Not found</html>", encoding="utf-8")
    # The message must name the file.
    with pytest.raises(ParsingError, match=r"bad\.pdf"):
        read_pages(path)
