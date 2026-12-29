"""Tests for the plans of the FAA Advisory Circulars. They never use the internet."""

from pathlib import Path

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.faa_circulars import plan_faa_ac_pages, plan_faa_acs
from arip.ingestion.sources import SOURCES

# The start of the real list of December 2026, with two of its rows.
LIST = """CHANGENUMBER,DATE,DOCUMENTNUMBER,OFFICE,TITLE
0,2023-10-16T05:00:00Z,91-67A,AFS-300,"MEL, Part 91"
1,2022-03-31T05:00:00Z,150/5300-13B,AAS-100,Airport Design
"""

# The page of an AC in the form of the real website, without its texts.
PAGE = """<dl class="documentInfoList"><dt>Number</dt> <dd>91-67A</dd>
<dt>Date issued</dt> <dd>2023-10-16</dd>
<dt>Content</dt> <dd><a href="https://www.faa.gov/media/AC%2091-67A.pdf">AC</a>
<a href="https://www.faa.gov/media/chg1.PDF">Change 1</a>
<a href="https://www.faa.gov/media/chg1.PDF">Change 1</a>
<a href="https://www.faa.gov/media/AC.doc">Word</a></dd>
<dt>Cancels</dt> <dd><a href="https://www.faa.gov/media/old.pdf">91-67</a></dd></dl>"""


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the pause between two requests, so that no test waits."""
    monkeypatch.setattr("arip.ingestion.downloader.time.sleep", lambda seconds: None)


def plan_pages(folder: Path, text: str) -> list[PlannedFile]:
    """Make the plan of the pages from a prepared list."""

    def faa(request: httpx.Request) -> httpx.Response:
        """Answer one request like the real website."""
        # The website has no rules for programs in this test.
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=text)  # The list

    # The transport replaces the internet.
    with Downloader(SOURCES["faa_ac"], httpx.MockTransport(faa)) as downloader:
        return plan_faa_ac_pages(downloader, folder)


def test_each_ac_gets_one_page(tmp_path: Path) -> None:
    """The number and the date are in the file name, and "/" becomes "_"."""
    # The list has a normal number and one with "/".
    files = plan_pages(tmp_path, LIST)

    # The FAA website also uses "_" in its addresses.
    assert [file.url.rsplit("/", 1)[1] for file in files] == ["91-67A", "150_5300-13B"]
    assert [file.path for file in files] == [
        tmp_path / "pages" / "91-67A_2023-10-16.html",
        tmp_path / "pages" / "150_5300-13B_2022-03-31.html",
    ]


# Each list is wrong in a different way.
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("<html></html>\n<p>Error</p>", "Cannot understand"),  # An error page
        (LIST.replace("91-67A", "../../x"), "Cannot understand"),  # Leaves the folder
        (LIST.replace("2023-10-16T05:00:00Z", ""), "Cannot understand"),  # No date
        (LIST.replace("150/5300-13B", "91-67A"), "appears twice"),
    ],
)
def test_unclear_list_gives_a_clear_error(tmp_path: Path, text: str, message: str) -> None:
    """A list that cannot be understood stops the program before the download."""
    # A wrong plan must never look like a complete one.
    with pytest.raises(DownloadError, match=message):
        plan_pages(tmp_path, text)


def plan_files(folder: Path, page: str) -> list[PlannedFile]:
    """Make the plan of the PDF files from a saved list with one AC and its page."""
    (folder / "lists").mkdir()
    (folder / "pages").mkdir()
    # An older list with another AC. Only the newest list may be used.
    (folder / "lists" / "current-20250101-000000.csv").write_text(LIST, encoding="utf-8")
    # The first three lines: the titles, one AC and the end.
    newest = LIST.partition("1,2022")[0]
    (folder / "lists" / "current-20261230-000000.csv").write_text(newest, encoding="utf-8")
    # An empty text means that the page was not downloaded.
    if page:
        (folder / "pages" / "91-67A_2023-10-16.html").write_text(page, encoding="utf-8")
    # The plan sends no request, so a real connection is never opened.
    with Downloader(SOURCES["faa_ac"]) as downloader:
        return plan_faa_acs(downloader, folder)


def test_plan_has_every_pdf_of_an_ac_once(tmp_path: Path) -> None:
    """The AC and its change are planned, but no Word file and no cancelled AC."""
    # The page has five links, but only two of them are wanted files.
    files = plan_files(tmp_path, PAGE)

    # The space in the first name becomes "_". The address stays as it was.
    assert files == [
        PlannedFile(
            url="https://www.faa.gov/media/AC%2091-67A.pdf",
            path=tmp_path / "files" / "91-67A" / "AC_91-67A.pdf",
        ),
        PlannedFile(
            url="https://www.faa.gov/media/chg1.PDF",
            path=tmp_path / "files" / "91-67A" / "chg1.PDF",
        ),
    ]


def test_search_result_gives_only_the_right_ac(tmp_path: Path) -> None:
    """The website sometimes answers with several documents instead of one page."""
    # Each result has a heading with the number, and then the same list as a page.
    entry = """<h2> {number} - Title - with a line </h2><dl><dt>Date issued</dt> <dd>{day}</dd>
    <dt>Content</dt> <dd><a href="https://www.faa.gov/media/{file}.pdf">AC</a></dd></dl>"""
    # Only the third result has both the right number and the right date.
    page = "<h2>Results for Document Number: 91-67A</h2>" + "".join(
        [
            entry.format(number="191-67A", day="2023-10-16", file="other"),
            entry.format(number="91-67A", day="2010-01-01", file="older"),
            entry.format(number="91-67A", day="2023-10-16", file="right"),
        ]
    )
    # The number and the date must both be the same as in the list.
    files = plan_files(tmp_path, page)
    assert [file.path.name for file in files] == ["right.pdf"]


def test_ac_that_is_listed_twice_keeps_all_files(tmp_path: Path) -> None:
    """AC 43-12A has two entries with the same number and date. No file may be lost."""
    # The second entry has one additional file.
    second = PAGE.replace("chg1.PDF", "chg2.pdf")
    # The heading separates the two entries.
    files = plan_files(tmp_path, PAGE + "<h2>Again</h2>" + second)
    assert [file.path.name for file in files] == ["AC_91-67A.pdf", "chg1.PDF", "chg2.pdf"]


def test_different_files_never_share_one_name(tmp_path: Path) -> None:
    """Windows sees "CHG1" and "chg1" as one name, so the second file gets a number."""
    # These two addresses are different, but their names are not.
    page = PAGE.replace("AC%2091-67A.pdf", "CHG%201.pdf").replace("chg1.PDF", "chg_1.pdf")
    # The first file keeps its simple name.
    files = plan_files(tmp_path, page)
    assert [file.path.name for file in files] == ["CHG_1.pdf", "chg_1_2.pdf"]


# Each page is wrong in a different way.
@pytest.mark.parametrize(
    ("page", "message"),
    [
        ("", "1 pages are missing"),
        ("<h2>Results for Document Number: 150</h2>", "does not describe"),
        (PAGE.replace("91-67A</dd>", "91-67</dd>"), "does not describe"),  # Another AC
        (PAGE.replace("2023-10-16", "1991-06-28"), "does not describe"),  # Another version
    ],
)
def test_missing_or_wrong_page_stops_the_plan(tmp_path: Path, page: str, message: str) -> None:
    """An AC is never left out silently, and never mixed with another one."""
    # The message must name the real problem.
    with pytest.raises(DownloadError, match=message):
        plan_files(tmp_path, page)


def test_files_need_the_list_first(tmp_path: Path) -> None:
    """The message says what to do if the first step was forgotten."""
    # The folder is empty, so there is no list.
    with (
        Downloader(SOURCES["faa_ac"]) as downloader,
        pytest.raises(DownloadError, match="faa_ac_pages first"),
    ):
        plan_faa_acs(downloader, tmp_path)


def test_ac_without_pdf_is_reported(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The log has the number of an AC that cannot be downloaded."""
    # Only the Word file and the cancelled AC are left on this page.
    assert plan_files(tmp_path, PAGE.replace("91-67A.pdf", "x.doc").replace("1.PDF", "1.doc")) == []
    assert "1 ACs have no PDF: 91-67A" in caplog.text
