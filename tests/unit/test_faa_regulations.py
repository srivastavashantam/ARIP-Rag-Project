"""Tests for the plan of the FAA regulations. They never use the internet."""

import json
from pathlib import Path

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.faa_regulations import plan_faa_regulations
from arip.ingestion.sources import SOURCES

# The real address of the regulations. No request really goes there.
FILE_URL = "https://www.govinfo.gov/bulkdata/ECFR/title-14/ECFR-title14.xml"


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the pause between two requests, so that no test waits."""
    monkeypatch.setattr("arip.ingestion.downloader.time.sleep", lambda seconds: None)


def plan(folder: Path, **changes: object) -> list[PlannedFile]:
    """Make the plan with a prepared GovInfo list. A test can change single values."""
    # The same fields as in the real list of December 2026.
    entry: dict[str, object] = {
        "justFileName": "ECFR-title14.xml",
        "link": FILE_URL,
        "size": 16142409,
        "formattedLastModifiedTime": "14-Dec-2026 22:21",
    } | changes
    # As on the real website, there is a second file with another name.
    pictures = entry | {"justFileName": "ECFR-title14-graphics.zip", "size": 1}

    def govinfo(request: httpx.Request) -> httpx.Response:
        """Answer one request like the real website."""
        # The website has no rules for programs.
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        # GovInfo sends a normal web page to a program that does not ask for JSON.
        if request.headers["Accept"] != "application/json":
            return httpx.Response(200, text="<!DOCTYPE html><html></html>")
        # The wanted file is the second one, so the name must be compared.
        return httpx.Response(200, text=json.dumps({"files": [pictures, entry]}))

    # The transport replaces the internet.
    with Downloader(SOURCES["ecfr"], httpx.MockTransport(govinfo)) as downloader:
        return plan_faa_regulations(downloader, folder)


def test_plan_has_the_newest_file(tmp_path: Path) -> None:
    """The plan has the address, the size and a name with the date of the file."""
    # The date comes from the list, not from the clock of this computer.
    expected = tmp_path / "ECFR-title14-2026-12-14-2221.xml"
    assert plan(tmp_path) == [PlannedFile(url=FILE_URL, path=expected, size_bytes=16142409)]

    # Only the small list was saved. The regulations wait for the start.
    assert not expected.exists()
    assert len(list((tmp_path / "lists").glob("title-14-*.json"))) == 1


# Each change makes the list wrong in a different way.
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"justFileName": "other.xml"}, "not in the GovInfo list"),
        ({"formattedLastModifiedTime": "yesterday"}, "Unknown date"),
        ({"size": "large"}, "Cannot understand"),  # The format of the list changed
    ],
)
def test_wrong_list_gives_a_clear_error(
    tmp_path: Path, changes: dict[str, object], message: str
) -> None:
    """A list that cannot be understood stops the program before the download."""
    # The message must say what is wrong.
    with pytest.raises(DownloadError, match=message):
        plan(tmp_path, **changes)
