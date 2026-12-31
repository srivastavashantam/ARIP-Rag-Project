"""Tests for the reading of the ACs and handbooks."""

from datetime import date
from pathlib import Path

import pytest
from conftest import PdfMaker

from arip.core.exceptions import ParsingError
from arip.parsing.faa_guidance import parse_faa_circular, parse_faa_handbook

TEXT = "This advisory circular shows one way to follow the rule.\n" * 6  # An ordinary page
LINK = "https://www.faa.gov/document.current"  # Only saved, never opened


def page(folder: Path, rows: dict[str, str]) -> Path:
    """Write the web page of an AC."""
    # Each name is followed by its value.
    lines = "".join(f"<dt>{name}</dt><dd><p>{value}</p></dd>" for name, value in rows.items())
    path = folder / "page.html"  # The page and the PDF file are two files
    path.write_text(f'<dl class="documentInfoList">{lines}</dl>', "utf-8")
    return path  # The parser reads this file


def test_an_ac_gets_the_details_of_its_page(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """The PDF file alone has no safe number and date."""
    # The rows of a usual page.
    rows = {"Number": "120-76D", "Title": "Flight Bags", "Status": "Active"}
    details = page(tmp_path, rows | {"Date issued": "2017-10-27"})  # The date is one more row
    # The PDF file and its page.
    document = parse_faa_circular(make_pdf(tmp_path / "ac.pdf", [TEXT]), details, "120-76D", LINK)
    assert (document.identifier, document.title) == ("AC 120-76D", "Flight Bags")
    assert document.issue_date == date(2017, 10, 27)
    assert document.legal_status == "guidance"  # It must never be shown as a rule
    assert (document.complete, document.problems) == (True, [])


def test_other_documents_of_the_page_are_not_used(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """The real page of AC 60-22 also shows two documents about engines."""
    path = tmp_path / "page.html"  # A page with three documents
    # The first list is an earlier edition with the same number.
    documents = [
        ("60-22", "Old Title", "Cancelled"),
        ("60-22", "Aeronautical Decision Making", "Active"),
        ("60-22-02", "Model JT3C-6 Engines", "Active"),
    ]
    path.write_text(
        "".join(
            f"<h2>{number} - {title}</h2>"
            f'<dl class="documentInfoList"><dt>Status</dt><dd>{state}</dd></dl>'
            for number, title, state in documents
        ),
        encoding="utf-8",
    )
    # The PDF file belongs to AC 60-22.
    document = parse_faa_circular(make_pdf(tmp_path / "ac.pdf", [TEXT]), path, "60-22", LINK)
    assert document.identifier == "AC 60-22"
    assert document.title == "Aeronautical Decision Making"
    assert document.problems == []  # The state is "Active"


def test_a_cancelled_ac_is_reported(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """The list has only current ACs, so this is a contradiction."""
    # The numbers of a few series have a slash.
    details = page(tmp_path, {"Number": "150/1-1", "Status": "Cancelled"})
    path = make_pdf(tmp_path / "ac.pdf", [TEXT])  # The PDF file itself is good
    document = parse_faa_circular(path, details, "150/1-1", LINK)
    assert document.problems == ["The web page gives the state 'Cancelled'"]


def test_the_page_of_another_ac_is_an_error(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """The wrong number would give a wrong citation."""
    path = make_pdf(tmp_path / "ac.pdf", [TEXT])  # The PDF file itself is good
    # The page has the details of AC 1-1 only.
    with pytest.raises(ParsingError, match="No details of AC 2-2"):
        parse_faa_circular(path, page(tmp_path, {"Number": "1-1"}), "2-2", LINK)


def test_a_scan_is_not_complete(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """ARIP must say that it cannot read the text."""
    path = make_pdf(tmp_path / "book.pdf", ["Stamp", ""])  # Two pages with one word in total
    # The number, title and year come from the list.
    document = parse_faa_handbook(path, "FAA-H-8083-31B", "Airframe", "2023")
    assert (document.complete, document.revision) == (False, "2023")
    assert any("scan" in problem for problem in document.problems)
