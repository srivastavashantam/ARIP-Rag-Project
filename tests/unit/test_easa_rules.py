"""Tests for the plan of the EASA rules. They never use the internet."""

from pathlib import Path

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.easa_rules import plan_easa_rules
from arip.ingestion.sources import SOURCES

# Two links in the form of the real page of December 2026, with short names.
PDF = '<a href="/en/downloads/1/en" type="application/pdf; length=270" title="{book}.pdf">PDF</a>'
# The XML files are inside a ZIP file.
ZIP = '<a href="/en/downloads/2/en" type="application/zip; length=93" title="{book}.zip">XML</a>'
# A normal link, which is not a file.
OTHER = '<a href="/en/domains/air-operations">Air Operations</a>'


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the pause between two requests, so that no test waits."""
    monkeypatch.setattr("arip.ingestion.downloader.time.sleep", lambda seconds: None)


def plan(folder: Path, page: str) -> list[PlannedFile]:
    """Make the plan from a prepared page."""

    def easa(request: httpx.Request) -> httpx.Response:
        """Answer one request like the real website."""
        # The website has no rules for programs.
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        # Each rule book has its own file names, as on the real website.
        book = "air" if request.url.path.endswith("air-operations") else "maintenance"
        # The page of this rule book.
        return httpx.Response(200, text=page.replace("{book}", book))

    # The transport replaces the internet.
    with Downloader(SOURCES["easa"], httpx.MockTransport(easa)) as downloader:
        return plan_easa_rules(downloader, folder)


def test_plan_has_two_files_for_each_rule_book(tmp_path: Path) -> None:
    """The plan has the addresses, names and sizes from both pages."""
    # A complete page with one additional normal link.
    files = plan(tmp_path, OTHER + PDF + ZIP)

    # Two rule books, each as PDF and ZIP. The normal link is not included.
    names = [file.path.name for file in files]
    assert names == ["air.pdf", "air.zip", "maintenance.pdf", "maintenance.zip"]
    # The first file, with every detail.
    assert files[0] == PlannedFile(
        url="https://www.easa.europa.eu/en/downloads/1/en",
        path=tmp_path / "rules" / "air.pdf",
        size_bytes=270,
    )

    # Only the two pages were saved. The rule books wait for the start.
    assert not (tmp_path / "rules").exists()
    assert len(list((tmp_path / "lists").glob("*.html"))) == 2


# Each page is wrong in a different way.
@pytest.mark.parametrize(
    ("page", "message"),
    [
        ("<html></html>", "Expected one PDF and one ZIP"),
        (PDF, "Expected one PDF and one ZIP"),  # The XML is missing
        (PDF + ZIP + ZIP, "Expected one PDF and one ZIP"),  # Which one is right?
        (PDF + ZIP.replace("length=93", ""), "Cannot understand"),  # No size
        (PDF + ZIP.replace("{book}", "../../x"), "Cannot understand"),  # Leaves the folder
    ],
)
def test_changed_page_gives_a_clear_error(tmp_path: Path, page: str, message: str) -> None:
    """A page that cannot be understood stops the program before the download."""
    # A wrong plan must never be shown as a correct number of files.
    with pytest.raises(DownloadError, match=message):
        plan(tmp_path, page)
