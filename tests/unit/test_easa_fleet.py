"""Tests for the plan of the European directives. They never use the internet."""

from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion import easa_fleet
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.easa_fleet import plan_easa_fleet
from arip.ingestion.sources import SOURCES

SITE = "https://ad.easa.europa.eu"  # The only website of this source
TITLE = "<title>EASA Safety Publications Tool</title>"  # The start of every real page


@pytest.fixture(autouse=True)
def small_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the pause, search only three types and show two results on a page."""
    monkeypatch.setattr("arip.ingestion.downloader.time.sleep", lambda seconds: None)
    monkeypatch.setattr(easa_fleet, "PRODUCTS", ("A319", "A320", "LEAP-1A"))
    monkeypatch.setattr(easa_fleet, "PAGE_SIZE", 2)


def row(number: str, *types: str) -> str:
    """Write one row like the real website."""
    # The real list has the models inside each type.
    names = "".join(f'<li class="type" title="Type">\n{t}\n<ul><li>x</li></ul></li>' for t in types)
    # The number stands in the address and in the text of the link.
    link = f'<a href="{SITE}/ad/{number}" class="easa_cd">{number}</a>'
    # The program finds the start of a row by "onmouseover".
    return f'<tr onmouseover="x"><td>{link}</td><td>{names}</td></tr>'


def plan(
    folder: Path, results: dict[str, list[str]], total: int | None = None
) -> list[PlannedFile]:
    """Make the plan with prepared rows for each type."""

    def website(request: httpx.Request) -> httpx.Response:
        """Answer one request like the real website."""
        # The website has no rules for programs in this test.
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        # The form has the name of the aircraft, and the address has the page.
        aircraft = parse_qs(request.content.decode())["fi_keyword"][0]
        # For example "/search/page-2".
        page = int(request.url.path.rsplit("-", 1)[1])
        rows = results[aircraft]  # All rows of this type
        count = len(rows) if total is None else total  # A test can give a wrong total
        # The program needs only the total from this sentence.
        heading = f"Displaying records 1 to 2 out of a total of {count} publications."
        # Each page shows the next two rows.
        body = "".join(rows[(page - 1) * 2 : page * 2])
        # The title is needed, because the downloader checks it.
        return httpx.Response(200, text=TITLE + heading + body)

    # The transport replaces the internet.
    with Downloader(SOURCES["easa"], httpx.MockTransport(website)) as downloader:
        return plan_easa_fleet(downloader, folder)


def test_directives_of_all_pages_and_types_are_planned(tmp_path: Path) -> None:
    """An AD can be on the second page, or only under another type."""
    # This AD is found twice.
    shared = row("2020-0002R1", "A319", "A320")
    # The searched word has its own tag on the real website.
    marked = row("2020-0003-E", '<span class="hit">A320</span>')
    # The first type has three results, so the last one is on the second page.
    files = plan(
        tmp_path,
        {
            "A319": [shared, row("F-2005-212", "A319"), row("2010-0001", "A319")],
            "A320": [marked, shared],
            "LEAP-1A": [row("2019-0001", "LEAP-1A/-1C")],  # One type for two models
        },
    )
    # Every AD is planned once, and the numbers are sorted.
    assert files == [
        PlannedFile(
            url=f"{SITE}/ad/{number}",
            path=tmp_path / "directives" / f"{number}.html",
            accept="text/html",
            signature=b"EASA Safety Publications Tool",
        )
        for number in ("2010-0001", "2019-0001", "2020-0002R1", "2020-0003-E", "F-2005-212")
    ]


# Each of these rows is found by the search, but it must not be planned.
@pytest.mark.parametrize(
    "other",
    [
        row("26-145", "A320"),  # A proposal
        row("2025-08", "A320"),  # Safety information
        row("2025-06R1", "A320"),  # Its first revision
        row("2026-0233", "CFM56-5B"),  # An engine whose text mentions the A320
        row("2026-0234", "A330", "A340"),  # Another aircraft
        row("2026-0235"),  # No aircraft at all
    ],
)
def test_other_results_are_left_out(tmp_path: Path, other: str) -> None:
    """Only mandatory directives for the fleet are planned."""
    assert plan(tmp_path, {"A319": [other], "A320": [other], "LEAP-1A": [other]}) == []


def test_incomplete_result_stops_the_plan(tmp_path: Path) -> None:
    """A missing row could be an important AD."""
    rows = [row("2020-0001", "A320")]  # The only row on every page
    # The heading promises three results, but only one comes.
    with pytest.raises(DownloadError, match="1 different results, but the total is 3"):
        plan(tmp_path, {"A319": rows, "A320": rows, "LEAP-1A": rows}, total=3)


def test_page_without_a_total_stops_the_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error page must not count as an empty list."""
    # No heading can be found any more.
    monkeypatch.setattr(easa_fleet, "TOTAL", easa_fleet.ROW)
    # The plan stops at the first page.
    with pytest.raises(DownloadError, match="Cannot understand"):
        plan(tmp_path, {"A319": [], "A320": [], "LEAP-1A": []})
