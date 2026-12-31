"""List the files of the Aeronautical Information Manual (AIM) of the FAA."""

import re
from datetime import UTC, datetime
from pathlib import Path

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile

# The first page has the list of chapters. The second page has the link to the PDF.
PUBLICATIONS_URL = "https://www.faa.gov/air_traffic/publications/"
INDEX_URL = f"{PUBLICATIONS_URL}atpubs/aim_html/"  # The address of the list of chapters

# Pages with text, for example "chap8_section_1.html" and "appendix_3.html".
TEXT_PAGE = re.compile(r'href="\./((?:chap\d+_section|appendix)_\d+\.html)"')

# Chapter pages, for example "chap_8.html". They only repeat the list of sections.
CHAPTER_PAGE = re.compile(r'href="\./chap_(\d+)\.html"')

# The date of the version, as the FAA writes it: "12/24/2026".
DATE = r"(\d{2}/\d{2}/\d{4})"
INDEX_DATE = re.compile(rf"Effective:</strong>\s*{DATE}")  # On the first page

# The link to the PDF. Its date follows in the same list entry, before "</li>".
PDF_LINK = re.compile(
    rf'href="(media/AIM_[\w.-]+\.pdf)"(?:(?!</li>).)*?effective {DATE}', re.DOTALL
)


def plan_faa_aim(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Read the two FAA pages and list the current AIM. Only the pages are downloaded.

    Args:
        downloader: The open connection to the source "faa_guidance".
        folder: The files go into "aim" and the pages into "lists" inside it.

    Returns:
        One HTML file for each section and appendix, and the complete PDF.

    Raises:
        AddressNotAllowedError: If an address is not approved or robots.txt refuses it.
        DownloadError: If a page cannot be downloaded or understood.
    """
    # The time in the name keeps every page. It proves what the FAA offered that day.
    now = f"{datetime.now(UTC):%Y%m%d-%H%M%S}"
    # Two pages, so that one of them can be checked with the other.
    index_path = folder / "lists" / f"aim-index-{now}.html"
    publications_path = folder / "lists" / f"aim-publications-{now}.html"  # Has the link to the PDF
    downloader.fetch(PlannedFile(url=INDEX_URL, path=index_path))
    downloader.fetch(PlannedFile(url=PUBLICATIONS_URL, path=publications_path))

    # Read both saved pages.
    pages, effective = _read_index(index_path)
    pdf = _find_pdf(publications_path, effective)  # Stops if the PDF is another version

    # The FAA uses the same page names for every version, so each version gets a folder.
    target = folder / "aim" / f"{datetime.strptime(effective, '%m/%d/%Y'):%Y-%m-%d}"
    # ARIP reads the HTML pages. The PDF is needed to check the text and has the pictures.
    files = [PlannedFile(url=INDEX_URL + page, path=target / page) for page in pages]
    files.append(PlannedFile(url=PUBLICATIONS_URL + pdf, path=target / Path(pdf).name))
    return files  # The FAA pages do not give any sizes


def _read_index(path: Path) -> tuple[list[str], str]:
    """Return the names of the text pages and the date of the version."""
    # A wrong letter is replaced, so that it cannot stop the reading.
    html = path.read_text(encoding="utf-8", errors="replace")
    # A page is linked more than once. A dictionary keeps each name once, in order.
    pages = list(dict.fromkeys(TEXT_PAGE.findall(html)))
    date = INDEX_DATE.search(html)  # None if the page has no date

    # Every chapter must have a section. If not, a part of the list is missing.
    chapters = set(CHAPTER_PAGE.findall(html))
    # The numbers of the chapters that have a section, for example "8".
    with_text = {found[1] for page in pages if (found := re.match(r"chap(\d+)_", page))}
    # A plan with a missing chapter would look like a complete one.
    if date is None or not chapters or chapters != with_text:
        raise DownloadError(f"Cannot understand the list of AIM chapters on {path.name}")
    return pages, date[1]  # [1] is the date without the word "Effective"


def _find_pdf(path: Path, effective: str) -> str:
    """Return the address of the PDF that belongs to the same version."""
    # A wrong letter is replaced, so that it cannot stop the reading.
    html = path.read_text(encoding="utf-8", errors="replace")
    # Each result has two parts: the address and the date.
    links = PDF_LINK.findall(html)
    # A PDF of another version could not be used to check the text of the pages.
    if len(links) != 1 or links[0][1] != effective:
        raise DownloadError(f"Expected one AIM PDF of {effective} on {path.name}, found {links}")
    return str(links[0][0])  # For example "media/AIM_Basic.pdf"
