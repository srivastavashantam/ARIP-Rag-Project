"""List the files of the FAA aviation handbooks."""

import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.web_page import Link, PageReader, clean

# The page with the table of all handbooks: number, title and year.
LIST_URL = "https://www.faa.gov/regulations_policies/handbooks_manuals/aviation"

# For example "FAA-H-8083-25C". The last letter is the revision.
NUMBER = re.compile(r"FAA-H-\d+-\d+[A-Z]?")

# Only simple names are accepted. A name such as "../x.pdf" could leave the folder.
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._()-]*\.pdf", re.IGNORECASE)

# Words that mark the PDF of a whole book, for example "(full book)".
WHOLE_BOOK = re.compile(r"\b(full|complete)\b", re.IGNORECASE)


def plan_faa_handbooks(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Read the FAA table and list the current handbooks. Only pages are downloaded.

    Leaflets and other documents without an FAA-H number are not included.

    Args:
        downloader: The open connection to the source "faa_guidance".
        folder: The files go into "handbooks" and the pages into "lists" inside it.

    Returns:
        The PDF files of every handbook, with its addenda and corrections.

    Raises:
        AddressNotAllowedError: If an address is not approved or robots.txt refuses it.
        DownloadError: If a page cannot be downloaded or understood.
    """
    # The time in the name keeps every page. It proves what the FAA offered that day.
    now = f"{datetime.now(UTC):%Y%m%d-%H%M%S}"
    lists = folder / "lists"  # The saved pages stay apart from the handbooks
    page = _read_page(downloader, LIST_URL, lists / f"handbooks-{now}.html")  # Has the table

    files = []  # Grows with every row
    # An addendum has no number of its own. It belongs to the handbook above it.
    number, table = "", 0
    # Go through the table from the top to the bottom.
    for row in page.rows:
        # Without line breaks, the texts can be compared.
        cells = [clean(cell) for cell in row.cells]
        # A row of column titles has no cells. A new number or table starts a new entry.
        if cells and (cells[0] or row.table != table):
            number, table = cells[0], row.table
        # Leaflets have other numbers, and some rows have none. They are not handbooks.
        if not cells or not number.startswith("FAA-H-"):
            continue
        # The number becomes a folder name, so its form must be exact.
        if not NUMBER.fullmatch(number) or len(row.links) != 1:
            raise DownloadError(f"Cannot understand the handbook row {cells}")

        # The link leads to a PDF or to a page with one or more PDF files.
        link = row.links[0]
        links = [link]  # Used if the link is already a PDF
        # This handbook has its own page. Save it and choose the files there.
        if not _is_pdf(link):
            page_path = lists / f"{number}-{now}.html"  # The number shows which handbook it is
            subpage = _read_page(downloader, urljoin(LIST_URL, link.address), page_path)
            # The title helps to find the PDF of the whole book.
            links = _choose_files(subpage.links, title=clean(link.text), number=number)
        files += [_planned(item, folder / "handbooks" / number) for item in links]
    return files  # An empty list is refused later by "find_missing"


def _read_page(downloader: Downloader, url: str, path: Path) -> PageReader:
    """Download one page and collect its links and rows."""
    downloader.fetch(PlannedFile(url=url, path=path))
    # The reader collects the links and rows while it goes through the text.
    reader = PageReader()
    reader.feed(path.read_text(encoding="utf-8", errors="replace"))
    return reader  # Its lists are complete now


def _choose_files(links: list[Link], *, title: str, number: str) -> list[Link]:
    """Take the PDF of the whole book, or all chapters if there is no such PDF."""
    pdfs = [link for link in links if _is_pdf(link)]  # The other links lead to normal pages
    # The whole book is marked with a word, or its link has the title of the book.
    whole = [
        link
        for link in pdfs
        if WHOLE_BOOK.search(link.text) or clean(link.text).casefold() == title.casefold()
    ]
    # Without a file, a handbook would be missing. With two books, the choice is unclear.
    if not pdfs or len(whole) > 1:
        raise DownloadError(f"{number}: found {len(pdfs)} PDF files and {len(whole)} whole books")
    # The whole book already has every chapter, so the chapters would be there twice.
    return whole or pdfs


def _planned(link: Link, folder: Path) -> PlannedFile:
    """Change a link into a planned file."""
    url = urljoin(LIST_URL, link.address)  # Adds the name of the website
    name = Path(urlsplit(url).path).name  # The last part of the address
    # The name comes from a web page, so it is checked before it is used.
    if not SAFE_NAME.fullmatch(name):
        raise DownloadError(f"File name not safe: {link.address}")
    return PlannedFile(url=url, path=folder / name)  # The FAA does not give the size


def _is_pdf(link: Link) -> bool:
    """Tell whether a link leads to a PDF file."""
    # Some addresses have more text after a "?", so only the path is compared.
    return urlsplit(link.address).path.lower().endswith(".pdf")
