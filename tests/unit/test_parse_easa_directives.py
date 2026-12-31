"""Tests for the reading of the details pages of EASA."""

from datetime import date
from pathlib import Path

import pytest

from arip.core.documents import Document
from arip.core.exceptions import ParsingError
from arip.parsing.easa_directives import parse_easa_directive


def read(folder: Path, title: str = "", name: str = "2006-0069R1", **changes: str) -> Document:
    """Write one page like the real website and read it."""
    rows = {
        "Number": "2006-0069R1",
        "Issued by": "Europe",
        "Issue date": "2006-04-07",
        "Effective date": "2006-04-21",
        # The types stand below their manufacturer, and models stand below a type.
        "Approval Holder / Type Designation": '<ul><li class="tc_holder">AIRBUS S.A.S.'
        "<ul><li>A319<ul><li>A319-111</li></ul></li><li>A320</li></ul></li></ul>",
    }
    # A keyword of Python cannot have a space, so "_" takes its place.
    rows |= {key.replace("_", " "): value for key, value in changes.items()}
    # Each row has a name and a value.
    table = "".join(f'<tr><td class="title">{k}</td><td>{v}</td></tr>' for k, v in rows.items())
    path = folder / f"{name}.html"  # The name of the file is the number
    # The heading has the number and the title.
    page = f'<h2>2006-0069R1 : {title}</h2><table class="table-detail">{table}</table>'
    path.write_text(page, encoding="utf-8")
    return parse_easa_directive(path)  # The function that is tested


def test_the_details_are_read(tmp_path: Path) -> None:
    """The aircraft and the dates decide if a directive applies."""
    document = read(tmp_path, "Fuel Pump")  # The usual page
    assert (document.identifier, document.title) == ("EASA AD 2006-0069R1", "Fuel Pump")
    assert (document.issue_date, document.start_date) == (date(2006, 4, 7), date(2006, 4, 21))
    assert document.applicability == "AIRBUS S.A.S.: A319, A319-111, A320"
    assert document.complete is False  # ARIP has no right to save the text itself


@pytest.mark.parametrize(
    ("title", "status"),
    [
        ("Fuel Pump", "active"),
        ("SUPERSEDED BY EASA AD 2007-0213", "superseded"),
        ("CANCELLED Fuel Pump", "cancelled"),
        ("CANCELLED and SUPERSEDED by 2007-0213", "superseded"),
    ],
)
def test_the_state_stands_in_the_title(tmp_path: Path, title: str, status: str) -> None:
    """An old directive must not be shown as valid."""
    assert read(tmp_path, title).status == status


def test_a_missing_date_is_reported(tmp_path: Path) -> None:
    """A date is never guessed."""
    document = read(tmp_path, "Fuel Pump", Effective_date="See text")  # Words instead of a date
    assert document.start_date is None
    assert document.problems == ["No effective date: 'See text'"]


def test_an_older_directive_belongs_to_its_country(tmp_path: Path) -> None:
    """Before 2003, France published the directives for Airbus."""
    document = read(tmp_path, "Fuel Pump", Issued_by="France")  # The other facts stay the same
    assert (document.authority, document.identifier) == ("France", "France AD 2006-0069R1")


def test_the_page_of_another_directive_is_an_error(tmp_path: Path) -> None:
    """It would give wrong dates."""
    # The page has the number 2006-0069R1.
    with pytest.raises(ParsingError, match="has the details of"):
        read(tmp_path, name="2007-0001")
