"""Tests for the plan of the DGCA CARs. They never use the internet."""

from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion.dgca_cars import plan_dgca_cars
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.sources import SOURCES

# The list of sections in the form of the real website, with two of the eleven sections.
SECTIONS = """<table><tr><th>Civil Aviation Requirements</th></tr>
<tr><td>SECTION 1 - GENERAL <a data-url="CivilAviationReqContent/6/161/x/html">View</a></td></tr>
<tr><td>SECTION  2 - AIRWORTHINESS
<a data-url="CivilAviationReqContent/6/160/x/html">View</a></td></tr></table>"""

# One row with a PDF. The code of the file is not readable, as on the real website.
ROW = """<tr><td><a data-url="dynamicPdf/{code}">Part I</a></td><td>Issue 2<br>28.05.2005</td>
<td>Subject</td><td>Rev 7</td><td>{day}</td></tr>"""

# The list of one section: a title, a normal CAR, a revoked CAR and a CAR without a PDF.
SECTION = (
    '<table><tr><td colspan="5">SERIES B - Title</td></tr>'
    + ROW.format(code="ab%2Bc%3D", day="10.05.2022")
    + ROW.format(code="other", day="").replace("Issue 2<br>28.05.2005", "REVOKED")
    + '<tr><td><a data-url="dynamicHtml/">Part II<div>The whole text</div></a></td>'
    + "<td>Issue 1</td><td>Subject</td><td></td><td></td></tr></table>"
)


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the pause between two requests, so that no test waits."""
    monkeypatch.setattr("arip.ingestion.downloader.time.sleep", lambda seconds: None)


def plan(folder: Path, sections: str = SECTIONS, section: str = SECTION) -> list[PlannedFile]:
    """Make the plan from prepared lists."""

    def dgca(request: httpx.Request) -> httpx.Response:
        """Answer one request like the real website."""
        # The website has no rules for programs.
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        # Only the start page is asked without a form.
        if request.method == "GET":
            return httpx.Response(200, text="Start page")
        # The form says which list is wanted.
        form = parse_qs(request.content.decode())
        # "0" asks for the list of sections, and every other code for one section.
        return httpx.Response(200, text=sections if form["contentId"] == ["0"] else section)

    # The transport replaces the internet.
    with Downloader(SOURCES["dgca"], httpx.MockTransport(dgca)) as downloader:
        return plan_dgca_cars(downloader, folder)


def test_plan_has_the_cars_that_are_in_force(tmp_path: Path) -> None:
    """The name has the series, part, issue and amendment. A revoked CAR is left out."""
    # The lists have a normal CAR, a revoked CAR and a CAR without a PDF.
    files = plan(tmp_path)

    # Both sections have the same prepared list, so each one gives one file.
    name = "Series-B_Part-I_Issue-2-28.05.2005_Rev-7_10.05.2022.pdf"
    assert [file.path for file in files] == [
        tmp_path / "cars" / "section-1" / name,
        tmp_path / "cars" / "section-2" / name,
    ]
    # The code must reach the website exactly as it was in the list.
    assert files[0].url.endswith("/Upload?flag=iframeAttachView&attachId=ab%2Bc%3D")
    assert files[0].signature == b"%PDF-"


def test_cars_without_a_pdf_are_reported(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The log says where the text of these CARs is, and names the revoked CAR."""
    caplog.set_level("INFO")  # Normal messages are needed here
    plan(tmp_path)
    assert "section-2: 1 CARs have their text in section-2-" in caplog.text
    assert "section-2: revoked CAR not planned: Series B" in caplog.text


# Each list is wrong in a different way.
@pytest.mark.parametrize(
    ("sections", "section", "message"),
    [
        ("<html></html>", SECTION, "list of sections"),
        # The second section has no number, so its CARs would be missing.
        (SECTIONS.replace("SECTION  2", "Part"), SECTION, "list of sections"),
        (SECTIONS, "<html></html>", "Not every CAR"),
        # This link stands outside the table, so no row describes it.
        (SECTIONS, SECTION + '<a data-url="dynamicPdf/x">New</a>', "Not every CAR"),
        (SECTIONS, SECTION + SECTION, "Two CARs have the name"),
        (SECTIONS, SECTION.replace("SERIES B", ""), "Cannot understand the row"),
        (SECTIONS, SECTION.replace("<td>Subject</td>", ""), "Cannot understand the row"),
    ],
)
def test_changed_list_gives_a_clear_error(
    tmp_path: Path, sections: str, section: str, message: str
) -> None:
    """A CAR is never left out silently."""
    # The message must name the real problem.
    with pytest.raises(DownloadError, match=message):
        plan(tmp_path, sections, section)
