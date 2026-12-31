"""Tests for the reading of the CARs of DGCA India."""

from datetime import date
from pathlib import Path

import pytest
from conftest import PdfMaker

from arip.core.exceptions import ParsingError
from arip.parsing.dgca_cars import CarEntry, parse_dgca_car, read_car_list

TEXT = "The operator shall keep a record of each maintenance task.\n" * 6  # An ordinary page


def row(part: str, link: str, issue: str = "Issue I 21.08.1990", rev: str = "28.02.2026") -> str:
    """Write one CAR of the list."""
    # The five columns of the real list.
    cells = [f"{part}{link}", issue, "Minimum Equipment List", "Rev 7", rev]
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"  # One row of the table


PDF = '<a data-url="dynamicPdf/123"></a>'  # The usual link
# A few CARs have their text inside the list. It can have a table of its own.
HIDDEN = (
    '<a data-url="dynamicHtml/"><div class="targetHtml"><p>1. Scope</p>'
    "<table><tr><td>A</td><td>B</td><td>C</td><td>D</td><td>E</td></tr></table></div></a>"
)


def save(folder: Path, *rows: str, name: str = "section-2-20261229-192905.html") -> Path:
    """Write the list of one section."""
    path = folder / name  # The name has the number of the section
    path.write_text(f"<table>{''.join(rows)}</table>", encoding="utf-8")
    return path  # The parser reads this file


SERIES = "<tr><td>SERIES 'x'</td></tr><tr><td>SERIES B - MEL</td></tr>"  # The row above the CARs


def test_the_list_is_read(tmp_path: Path) -> None:
    """The series stands above the CARs, and a small "l" is often written for "I"."""
    # The number "lV" has a small "l".
    entry = read_car_list(save(tmp_path, SERIES, row("Part lV", PDF)))[0]
    assert (entry.section, entry.series, entry.code) == ("2", "B", "123")
    assert entry.identifier == "CAR Section 2 Series B Part IV"


def test_the_hidden_text_is_not_a_row_of_the_list(tmp_path: Path) -> None:
    """The table inside the text has five columns as well."""
    # The hidden text has a table of its own.
    entries = read_car_list(save(tmp_path, SERIES, row("Part I", HIDDEN)))
    assert len(entries) == 1
    assert entries[0].text == "1. Scope\nA | B | C | D | E |"
    document = parse_dgca_car(entries[0], None)  # There is no PDF file
    assert document.sections[0].page is None  # There are no pages


def test_a_revoked_car_is_left_out(tmp_path: Path) -> None:
    """It is not in force, so it must not be shown as a rule."""
    # Only the second one is in force.
    path = save(tmp_path, SERIES, row("Part I", PDF, "REVOKED"), row("Part II", PDF))
    assert [entry.part for entry in read_car_list(path)] == ["Part II"]


def test_a_changed_list_is_an_error(tmp_path: Path) -> None:
    """Without a CAR or a series, the website has changed."""
    with pytest.raises(ParsingError, match="No CAR"):  # The list has no row with a link
        read_car_list(save(tmp_path, SERIES))
    with pytest.raises(ParsingError, match="No series"):  # The CAR has no series above it
        read_car_list(save(tmp_path, row("Part I", PDF)))
    # The number of the section comes from the name of the file.
    with pytest.raises(ParsingError, match="No section number"):
        read_car_list(save(tmp_path, name="list.html"))


def car(issue: str = "Issue IV 21.08.1990", day: str = "28.02.2026", text: str = "") -> CarEntry:
    """Describe one CAR of the list."""
    # The same facts as in a row of the list.
    return CarEntry("2", "B", "Part I", issue, "MEL", "Rev 7", day, "123", text)


def test_a_car_becomes_a_document(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """India writes the day first. The start date is not guessed."""
    document = parse_dgca_car(car(), make_pdf(tmp_path / "car.pdf", [TEXT]))  # The row and its file
    assert (document.identifier, document.legal_status) == (
        "CAR Section 2 Series B Part I",
        "binding",
    )
    assert document.issue_date == date(1990, 8, 21)
    assert document.details["amendment_date"] == "2026-02-28"
    assert document.start_date is None
    assert "2027-01-01" in document.details["warning"]  # The parent rules change on this day
    assert (document.complete, document.problems) == (True, [])


def test_an_impossible_date_is_reported(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """A typing mistake must not become another day."""
    path = make_pdf(tmp_path / "car.pdf", [TEXT])  # The file itself is good
    document = parse_dgca_car(car("Issue IV", "31.02.2026"), path)  # February has no 31st day
    assert document.issue_date is None
    assert document.problems == [
        "Amendment date not understood: 31.02.2026",
        "No issue date in 'Issue IV'",
    ]


def test_a_scan_and_a_missing_file_are_different(tmp_path: Path, make_pdf: PdfMaker) -> None:
    """A scan needs text recognition. A missing file must be asked for at DGCA."""
    scan = parse_dgca_car(car(), make_pdf(tmp_path / "scan.pdf", [""]))  # A page without any word
    assert scan.complete is False
    assert "scan" in scan.problems[-1]
    missing = parse_dgca_car(car(), None)  # The website has the row, but no file
    assert missing.complete is False
    assert missing.problems == ["No PDF file and no text on the website for this CAR"]
