"""Tests for the plans of the AIM and the FAA handbooks. They never use the internet."""

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.faa_aim import plan_faa_aim
from arip.ingestion.faa_handbooks import plan_faa_handbooks
from arip.ingestion.sources import SOURCES

# The two AIM pages in the form of December 2026, but much shorter.
AIM_INDEX = """
<a href="chap_1.html">Chapter 1</a> <a href="./chap_1.html">Air Navigation</a>
<a href="./chap1_section_1.html">Aids</a> <a href="./chap1_section_2.html">PBN</a>
<a href="./appendix_1.html">Appendix 1</a> <a href="./appendix_1.html">Next</a>
<p><strong>Effective:</strong> 12/24/2026</p>
"""
# The first entry has a date but no PDF. The last one is another document.
AIM_PUBLICATIONS = """
<li><a href="atpubs/aim_html/index.html">AIM</a> (effective 12/24/2026)</li>
<li><a href="media/AIM_Basic.pdf">AIM</a> <small>(effective 12/24/2026)</small></li>
<li><a href="media/PCG_Basic.pdf">Glossary</a> (effective 12/24/2026)</li>
"""

# The handbook list: a PDF with an addendum, two books with own pages, and other documents.
HANDBOOKS = """
<table><tr><th>FAA Number</th><th>Title</th></tr>
<tr><td>FAA-H-8083-1B</td><td><a href="/files/weight.pdf">Weight</a></td></tr>
<tr><td>&nbsp;</td><td><a href="/files/Addendum_(MOSAIC).pdf">Addendum</a></td></tr>
<tr><td>FAA-H-8083-3C</td><td><a href="/airplane">Airplane Handbook</a></td></tr>
<tr><td>FAA-H-8083-11B</td><td><a href="/balloon">Balloon Handbook</a></td></tr></table>
<table><tr><td></td><td><a href="/chart">Chart Guide</a></td></tr>
<tr><td>FAA-P-8740-39</td><td><a href="/files/tips.pdf">Safety Tips</a></td></tr></table>
"""
# This book has one PDF with everything, and its chapters.
AIRPLANE = '<a href="/a/full.pdf">Airplane (full book)</a> <a href="/a/ch1.pdf">Chapter 1</a>'
# This book has only its parts. The first one is not the whole book.
BALLOON = '<a href="/b/front.pdf">Balloon Handbook Front</a> <a href="/b/ch1.pdf">Chapter 1</a>'


@pytest.fixture(autouse=True)
def no_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the pause between two requests, so that no test waits."""
    monkeypatch.setattr("arip.ingestion.downloader.time.sleep", lambda seconds: None)


def make_plan(
    plan: Callable[[Downloader, Path], list[PlannedFile]], folder: Path, pages: dict[str, str]
) -> list[str]:
    """Make a plan from prepared pages and return each address with its place."""

    def faa(request: httpx.Request) -> httpx.Response:
        """Answer one request like the real website."""
        # The longest matching ending wins, because "/" also matches other addresses.
        for ending in sorted(pages, key=len, reverse=True):
            if request.url.path.endswith(ending):
                return httpx.Response(200, text=pages[ending])  # A normal page
        return httpx.Response(404)  # Also for robots.txt, which means: no rules

    # The transport replaces the internet.
    with Downloader(SOURCES["faa_guidance"], httpx.MockTransport(faa)) as downloader:
        files = plan(downloader, folder)
    # Short lines are easy to compare: the address path and the place in the folder.
    return [
        f"{httpx.URL(file.url).path} -> {file.path.relative_to(folder).as_posix()}"
        for file in files
    ]


def test_aim_plan_has_every_section_and_the_pdf(tmp_path: Path) -> None:
    """Each text page is listed once, in a folder with the date of the version."""
    # Two complete pages.
    pages = {"/aim_html/": AIM_INDEX, "/publications/": AIM_PUBLICATIONS}

    # The chapter page is not included, because it only repeats the list of sections.
    web, here = "/air_traffic/publications", "aim/2026-12-24"
    assert make_plan(plan_faa_aim, tmp_path, pages) == [
        f"{web}/atpubs/aim_html/chap1_section_1.html -> {here}/chap1_section_1.html",
        f"{web}/atpubs/aim_html/chap1_section_2.html -> {here}/chap1_section_2.html",
        f"{web}/atpubs/aim_html/appendix_1.html -> {here}/appendix_1.html",
        f"{web}/media/AIM_Basic.pdf -> {here}/AIM_Basic.pdf",
    ]
    # Only the two list pages were saved. The AIM itself waits for the start.
    assert not (tmp_path / "aim").exists()


# Each case changes one page in a different way.
@pytest.mark.parametrize(
    ("index", "publications", "message"),
    [
        ("<html></html>", AIM_PUBLICATIONS, "list of AIM chapters"),
        (AIM_INDEX.replace("Effective", ""), AIM_PUBLICATIONS, "list of AIM chapters"),
        # Chapter 2 has no section, so a part of the list is missing.
        (AIM_INDEX + '<a href="./chap_2.html">2</a>', AIM_PUBLICATIONS, "list of AIM chapters"),
        (AIM_INDEX, "<html></html>", "Expected one AIM PDF"),
        # The pages and the PDF are different versions.
        (AIM_INDEX.replace("12/24", "08/06"), AIM_PUBLICATIONS, "Expected one AIM PDF"),
    ],
)
def test_changed_aim_page_gives_a_clear_error(
    tmp_path: Path, index: str, publications: str, message: str
) -> None:
    """A page that cannot be understood stops the program before the download."""
    # One of the two pages is changed.
    pages = {"/aim_html/": index, "/publications/": publications}
    # The message must name the real problem.
    with pytest.raises(DownloadError, match=message):
        make_plan(plan_faa_aim, tmp_path, pages)


def test_handbook_plan_has_whole_books_parts_and_addenda(tmp_path: Path) -> None:
    """Every handbook is complete, and no chapter is listed twice."""
    # The table and the pages of the two books.
    pages = {"/aviation": HANDBOOKS, "/airplane": AIRPLANE, "/balloon": BALLOON}

    # The addendum stands with its handbook. The guide and the leaflet are not included.
    assert make_plan(plan_faa_handbooks, tmp_path, pages) == [
        "/files/weight.pdf -> handbooks/FAA-H-8083-1B/weight.pdf",
        "/files/Addendum_(MOSAIC).pdf -> handbooks/FAA-H-8083-1B/Addendum_(MOSAIC).pdf",
        "/a/full.pdf -> handbooks/FAA-H-8083-3C/full.pdf",
        "/b/front.pdf -> handbooks/FAA-H-8083-11B/front.pdf",
        "/b/ch1.pdf -> handbooks/FAA-H-8083-11B/ch1.pdf",
    ]


def test_link_with_the_title_is_the_whole_book(tmp_path: Path) -> None:
    """Some pages do not write "full". The link then has the title of the book."""
    # The line break in the title is normal on web pages.
    airplane = AIRPLANE.replace("Airplane (full book)", "Airplane\n Handbook")
    # Only the page of the airplane handbook is different.
    pages = {"/aviation": HANDBOOKS, "/airplane": airplane, "/balloon": BALLOON}
    # The chapter of the airplane handbook is not in the plan.
    assert "/a/ch1.pdf" not in " ".join(make_plan(plan_faa_handbooks, tmp_path, pages))


# Each case changes one page in a different way.
@pytest.mark.parametrize(
    ("table", "airplane", "message"),
    [
        (HANDBOOKS, "<html></html>", "found 0 PDF files"),
        (HANDBOOKS, AIRPLANE + AIRPLANE, "2 whole books"),  # Which one is right?
        (HANDBOOKS.replace("8083-1B", "../x"), AIRPLANE, "Cannot understand"),
        (HANDBOOKS.replace("weight.pdf", "a%2Fb.pdf"), AIRPLANE, "not safe"),
    ],
)
def test_changed_handbook_page_gives_a_clear_error(
    tmp_path: Path, table: str, airplane: str, message: str
) -> None:
    """A handbook is never left out silently."""
    # The balloon page stays correct, so only the changed page can cause the error.
    pages = {"/aviation": table, "/airplane": airplane, "/balloon": BALLOON}
    # The message must name the real problem.
    with pytest.raises(DownloadError, match=message):
        make_plan(plan_faa_handbooks, tmp_path, pages)
