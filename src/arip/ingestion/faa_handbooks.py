"""List the files of the FAA aviation handbooks."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile

# The page with the table of all handbooks: number, title and year.
LIST_URL = "https://www.faa.gov/regulations_policies/handbooks_manuals/aviation"

# For example "FAA-H-8083-25C". The last letter is the revision.
NUMBER = re.compile(r"FAA-H-\d+-\d+[A-Z]?")

# Only simple names are accepted. A name such as "../x.pdf" could leave the folder.
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._()-]*\.pdf", re.IGNORECASE)

# Words that mark the PDF of a whole book, for example "(full book)".
WHOLE_BOOK = re.compile(r"\b(full|complete)\b", re.IGNORECASE)


# A small container for two values. @dataclass writes the __init__ function.
@dataclass
class _Link:
    """One link of a page."""

    address: str  # As written on the page, so it can be short
    text: str = ""  # The words that a visitor sees


# A handbook is one row: number, title with its link, and year.
@dataclass
class _Row:
    """One row of a table."""

    table: int  # Counts the tables on the page, starting at 1
    cells: list[str] = field(default_factory=list)  # The text of each column
    links: list[_Link] = field(default_factory=list)  # The links in all columns


# HTMLParser reads the page and calls the handle_... functions for every tag and text.
class _PageReader(HTMLParser):
    """Collect the links and the table rows of one page."""

    def __init__(self) -> None:
        """Start with empty lists."""
        super().__init__()
        self.links: list[_Link] = []  # All links of the page
        self.rows: list[_Row] = []  # The rows of all tables
        self._tables = 0  # How many tables were opened so far
        self._in_cell = False  # True between <td> and </td>
        self._in_link = False  # True between <a> and </a>

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open a table, a row, a column or a link."""
        # Only these four tags are needed. Column titles use "th", so they are left out.
        if tag == "table":
            self._tables += 1
        elif tag == "tr":  # A new row
            self.rows.append(_Row(self._tables))
        elif tag == "td" and self.rows:  # A new column in the last row
            self.rows[-1].cells.append("")
            self._in_cell = True  # The next text belongs to this column
        elif tag == "a":
            # A link without an address gets an empty text.
            link = _Link(dict(attrs).get("href") or "")
            self.links.append(link)
            self._in_link = True  # The next text belongs to this link
            # The same link also belongs to its row.
            if self._in_cell:
                self.rows[-1].links.append(link)

    def handle_data(self, data: str) -> None:
        """Add the text to the open link and to the open column."""
        # A text can arrive in several parts, so each part is added.
        if self._in_link:
            self.links[-1].text += data
        # A text inside a link in a column belongs to both.
        if self._in_cell:
            self.rows[-1].cells[-1] += data

    def handle_endtag(self, tag: str) -> None:
        """Close a column or a link."""
        # The text after this tag belongs to something else.
        if tag == "td":
            self._in_cell = False
        elif tag == "a":
            self._in_link = False  # The link is complete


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
        cells = [_clean(cell) for cell in row.cells]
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
            links = _choose_files(subpage.links, title=_clean(link.text), number=number)
        files += [_planned(item, folder / "handbooks" / number) for item in links]
    return files  # An empty list is refused later by "find_missing"


def _read_page(downloader: Downloader, url: str, path: Path) -> _PageReader:
    """Download one page and collect its links and rows."""
    downloader.fetch(PlannedFile(url=url, path=path))
    # The reader collects the links and rows while it goes through the text.
    reader = _PageReader()
    reader.feed(path.read_text(encoding="utf-8", errors="replace"))
    return reader  # Its lists are complete now


def _choose_files(links: list[_Link], *, title: str, number: str) -> list[_Link]:
    """Take the PDF of the whole book, or all chapters if there is no such PDF."""
    pdfs = [link for link in links if _is_pdf(link)]  # The other links lead to normal pages
    # The whole book is marked with a word, or its link has the title of the book.
    whole = [
        link
        for link in pdfs
        if WHOLE_BOOK.search(link.text) or _clean(link.text).casefold() == title.casefold()
    ]
    # Without a file, a handbook would be missing. With two books, the choice is unclear.
    if not pdfs or len(whole) > 1:
        raise DownloadError(f"{number}: found {len(pdfs)} PDF files and {len(whole)} whole books")
    # The whole book already has every chapter, so the chapters would be there twice.
    return whole or pdfs


def _planned(link: _Link, folder: Path) -> PlannedFile:
    """Change a link into a planned file."""
    url = urljoin(LIST_URL, link.address)  # Adds the name of the website
    name = Path(urlsplit(url).path).name  # The last part of the address
    # The name comes from a web page, so it is checked before it is used.
    if not SAFE_NAME.fullmatch(name):
        raise DownloadError(f"File name not safe: {link.address}")
    return PlannedFile(url=url, path=folder / name)  # The FAA does not give the size


def _is_pdf(link: _Link) -> bool:
    """Tell whether a link leads to a PDF file."""
    # Some addresses have more text after a "?", so only the path is compared.
    return urlsplit(link.address).path.lower().endswith(".pdf")


def _clean(text: str) -> str:
    """Change line breaks and repeated spaces into single spaces."""
    return " ".join(text.split())  # Also removes the special space of web pages
