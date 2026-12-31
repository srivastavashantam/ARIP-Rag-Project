"""Tests for the plan of the EASA Airworthiness Directives. They never use the internet."""

import logging
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.easa_directives import (
    find_numbers,
    plan_easa_directives,
    plan_easa_searches,
)
from arip.ingestion.sources import SOURCES

# Both plan functions have the same form.
Plan = Callable[[Downloader, Path], list[PlannedFile]]


def refuse(request: httpx.Request) -> httpx.Response:
    """Fail the test, because the plan needs no request."""
    # The message shows which address was asked.
    raise AssertionError(f"Unexpected request: {request.url}")


def plan(raw: Path, make_plan: Plan = plan_easa_directives) -> list[PlannedFile]:
    """Make a plan with the FAA documents inside the folder "raw"."""
    # The transport replaces the internet.
    with Downloader(SOURCES["easa"], httpx.MockTransport(refuse)) as downloader:
        return make_plan(downloader, raw / "easa")


def save_faa(raw: Path, text: str) -> None:
    """Save one FAA AD with this text."""
    # The real folder also has one folder for each year.
    folder = raw / "faa_ad" / "documents" / "2024"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "1.xml").write_text(f"<RULE>{text}</RULE>", encoding="utf-8")


def save_search(raw: Path, base: str, numbers: list[str], total: int | None = None) -> None:
    """Save a search result like the real website."""
    # The real page has the total in its heading and one link for each AD.
    links = [f'<a href="https://ad.easa.europa.eu/ad/{n}" class="easa_cd">{n}</a>' for n in numbers]
    count = len(numbers) if total is None else total  # A test can give a wrong total
    # The usual heading for several results.
    heading = f"Displaying records 1 to {len(numbers)} out of a total of {count} publications."
    # One result has another wording, and an empty result has no heading.
    if count == 1:
        heading = "Displaying  1 record in total."
    elif count == 0:  # The website found nothing
        heading = "Sorry, no results found for your query."
    # The name of the file is the number that was searched.
    folder = raw / "easa" / "searches"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{base}.html").write_text(heading + "".join(links), encoding="utf-8")


# Each text is written like a sentence of a real FAA AD.
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("as specified in EASA AD 2026-0060R1, dated June 9", {"2026-0060R1"}),
        ("EASA Emergency AD 2017-0024-E", {"2017-0024-E"}),
        ("European Aviation Safety Agency AD 2012-0123 R2", {"2012-0123R2"}),
        ("EASA AD 2019\u20130188", {"2019-0188"}),  # A longer dash
        ("EASA AD 2019&#x2013;0188", {"2019-0188"}),  # The same dash, written as a code
        ("EASA AD 2019- 0188", {"2019-0188"}),  # The printed line ended here
        ("EASA <E T='03'>AD 2019-</E>0188", {"2019-0188"}),  # A tag inside the number
        ("EASA ADs 2019-0188 and 2020-0001", {"2019-0188", "2020-0001"}),
        ("EASA AD 2019-0188 replaces it", {"2019-0188"}),  # "R" of another word
        ("EASA is named. Docket No. FAA-2019-0188", set()),  # A number of the FAA
        ("EASA is named. Docket No. FAA 2017-0556", set()),
        ("DGAC AD F-2005-101 (EASA approval 2005-5886)", set()),  # Only an approval
        ("the EASA STC 2004-2872", set()),  # A permitted change of an aircraft
        ("[FR Doc. 2010-1290 Filed 1-25-10]", set()),  # EASA is not named
        ("EASA AD 2019-01881", set()),  # Too many digits
    ],
)
def test_only_numbers_of_easa_directives_are_found(text: str, expected: set[str]) -> None:
    """The FAA uses numbers of the same form for other things."""
    assert find_numbers(text) == expected


def test_each_number_is_searched_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Revisions and FAA documents can repeat a number, but one search finds all of them."""
    save_faa(tmp_path, "EASA ADs 2020-0002, 2020-0002R1 and 2033-0010")
    # The other two files stand next to the first one.
    folder = tmp_path / "faa_ad" / "documents" / "2024"
    # A text file is read as well, but a record file is not.
    (folder / "2.txt").write_text("EASA ADs 2020-0002 and 2019-0001-E", encoding="utf-8")
    (folder / "downloads.jsonl").write_text("EASA AD 2018-0009", encoding="utf-8")

    # The year 2033 is a typing mistake of the FAA, so it gives a warning and no search.
    with caplog.at_level(logging.WARNING):
        files = plan(tmp_path, plan_easa_searches)
    assert "2033-0010" in caplog.text
    # The searches are sorted, and the form has the number without its revision.
    assert files == [
        PlannedFile(
            url="https://ad.easa.europa.eu/search/",
            path=tmp_path / "easa" / "searches" / f"{base}.html",
            accept="text/html",
            form={"fi_action": "simple", "fi_keyword": base},
            signature=b"EASA Safety Publications Tool",
        )
        for base in ("2019-0001", "2020-0002")
    ]


def test_page_of_the_revision_that_easa_offers(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The FAA names an old revision, and EASA has only the newest one."""
    save_faa(tmp_path, "EASA ADs 2019-0171, 2018-0135 and 2012-1093")
    # The first search also finds another AD that only mentions the number.
    save_search(tmp_path, "2019-0171", ["2019-0171R2", "2019-0189"])
    save_search(tmp_path, "2018-0135", ["2018-0135"])
    save_search(tmp_path, "2012-1093", [])

    # A number without any page is named in the log.
    with caplog.at_level(logging.INFO):
        files = plan(tmp_path)
    assert "EASA has no page for: 2012-1093" in caplog.text
    assert "no longer offers: 2" in caplog.text  # 2019-0171 and 2012-1093
    # Only revisions of the named ADs are planned.
    assert files == [
        PlannedFile(
            url=f"https://ad.easa.europa.eu/ad/{number}",
            path=tmp_path / "easa" / "directives" / f"{number}.html",
            accept="text/html",
            signature=b"EASA Safety Publications Tool",
        )
        for number in ("2018-0135", "2019-0171R2")
    ]


def test_incomplete_search_stops_the_plan(tmp_path: Path) -> None:
    """A missing search or a second page could hide an AD."""
    save_faa(tmp_path, "EASA AD 2019-0171")
    # Nothing was searched yet.
    with pytest.raises(DownloadError, match="1 searches are missing"):
        plan(tmp_path)
    # The heading promises more ADs than the page has.
    save_search(tmp_path, "2019-0171", ["2019-0171R2"], total=30)
    # The numbers of the page are then not used.
    with pytest.raises(DownloadError, match="not complete"):
        plan(tmp_path)
    # An error page has no heading at all.
    (tmp_path / "easa" / "searches" / "2019-0171.html").write_text("Error", encoding="utf-8")
    # It must not count as "nothing found".
    with pytest.raises(DownloadError, match="not complete"):
        plan(tmp_path)


@pytest.mark.parametrize("make_plan", [plan_easa_searches, plan_easa_directives])
def test_faa_directives_are_needed_first(tmp_path: Path, make_plan: Plan) -> None:
    """Without them, an empty plan would look like a finished download."""
    # The message names the data set that is missing.
    with pytest.raises(DownloadError, match="faa_directives first"):
        plan(tmp_path, make_plan)
