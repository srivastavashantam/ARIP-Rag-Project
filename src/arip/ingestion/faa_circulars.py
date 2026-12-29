"""List the files of the current FAA Advisory Circulars (ACs).

The FAA list has no links to the PDF files. They stand on the page of each AC, so the
pages are downloaded first and the PDF files afterwards.
"""

import csv
import html
import logging
import re
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from pydantic import BaseModel, Field, ValidationError

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile

# Messages of this file appear in the log under "arip.ingestion.faa_circulars".
logger = logging.getLogger(__name__)

# All pages about ACs have an address that starts like this.
WEBSITE = "https://www.faa.gov/regulations_policies/advisory_circulars/index.cfm/go/"
LIST_URL = f"{WEBSITE}document.exportAll/statusID/2"  # 2 means: current ACs
PAGE_URL = f"{WEBSITE}document.current/documentNumber/"  # The number of the AC follows

# For example "91-67A" and "150/5300-13B". The number becomes a part of a file name.
NUMBER = r"^[A-Za-z0-9][A-Za-z0-9.-]*(/[A-Za-z0-9.-]+)?$"

# A page is a list of titles (dt) and values (dd). These two values are compared.
PAGE_NUMBER = re.compile(r"<dt>Number</dt>\s*<dd>\s*(.*?)\s*</dd>", re.DOTALL)
# The date is written like "2023-10-16".
PAGE_DATE = re.compile(r"<dt>Date issued</dt>\s*<dd>\s*(.*?)\s*</dd>", re.DOTALL)

# A search result has no "Number". Its heading is "20-146A - Title of the AC".
HEADING = re.compile(r"^[^>]*>\s*(\S+) - ")

# The files stand below "Content". The next title, such as "Cancels", ends this part.
PAGE_FILES = re.compile(r"<dt>Content</dt>(.*?)(?:<dt>|</dl>)", re.DOTALL)
LINK = re.compile(r'<a\b[^>]*href="([^"]+)"')  # The address of one link


# The names after "alias" are the column titles of the FAA list.
class Circular(BaseModel):
    """One row of the FAA list.

    Attributes:
        number: The number of the AC, for example "150/5300-13B".
        issued: The date in the FAA list.
    """

    # A number of another form is refused, because it could leave the folder.
    number: str = Field(alias="DOCUMENTNUMBER", pattern=NUMBER)
    issued: datetime = Field(alias="DATE")  # The list writes "1997-12-01T06:00:00Z"

    @property
    def safe_number(self) -> str:
        """The number without "/". The FAA uses the same form in its addresses."""
        return self.number.replace("/", "_")  # "150/5300-13B" becomes "150_5300-13B"

    @property
    def day(self) -> date:
        """The date without the time, which has no meaning in this list."""
        return self.issued.date()  # Used in the name of the page


def plan_faa_ac_pages(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Download the FAA list and plan the page of each current AC.

    Args:
        downloader: The open connection to the source "faa_ac".
        folder: The pages go into "pages" and the list into "lists" inside it.

    Returns:
        One HTML page for each AC.

    Raises:
        AddressNotAllowedError: If an address is not approved or robots.txt refuses it.
        DownloadError: If the list cannot be downloaded or understood.
    """
    # The time in the name keeps every list. It proves which ACs were current that day.
    path = folder / "lists" / f"current-{datetime.now(UTC):%Y%m%d-%H%M%S}.csv"
    downloader.fetch(PlannedFile(url=LIST_URL, path=path))
    # Each row of the list becomes one page.
    return [
        PlannedFile(url=PAGE_URL + item.safe_number, path=page_path(item, folder))
        for item in read_list(path)
    ]


def page_path(item: Circular, folder: Path) -> Path:
    """Return the place of the page of one AC."""
    # A changed AC gets a new date in the list, so its new page is downloaded as well.
    return folder / "pages" / f"{item.safe_number}_{item.day}.html"


def read_list(path: Path) -> list[Circular]:
    """Read the FAA list.

    Args:
        path: The saved CSV file.

    Returns:
        The ACs in the order of the list.

    Raises:
        DownloadError: If a row is not clear or a number appears twice.
    """
    # "utf-8-sig" also accepts a file with an invisible mark at its start.
    try:
        with path.open(encoding="utf-8-sig", newline="") as file:
            # DictReader connects each value with the title of its column.
            items = [Circular.model_validate(row) for row in csv.DictReader(file)]
    # The first error is a wrong value, the others are a file that is not a CSV text.
    except (ValidationError, UnicodeDecodeError, csv.Error) as error:
        raise DownloadError(f"Cannot understand the list {path.name}: {error}") from error

    # Two ACs with one number would share one page, and one of them would be lost.
    if len({item.number for item in items}) != len(items):
        raise DownloadError(f"A number appears twice in {path.name}")
    return items  # An empty list is refused later by "find_missing"


def plan_faa_acs(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Read the saved pages and plan the PDF files. Nothing is downloaded here.

    Args:
        downloader: Not used, because the pages are already here. All plans have the
            same arguments, so that one program can start them.
        folder: The folder with "pages" and "lists". The files go into "files".

    Returns:
        Every PDF file of every current AC. An AC can have several, such as changes.

    Raises:
        DownloadError: If a page is missing, belongs to another AC or is not clear.
    """
    # The time is in the name, so the last name in the alphabet is the newest list.
    newest = max((folder / "lists").glob("current-*.csv"), default=None)
    # The pages and their list are the first step.
    if newest is None:
        raise DownloadError("Download the data set faa_ac_pages first")
    items = read_list(newest)  # All ACs that were current that day

    # Without its page, an AC would be missing from the plan and nobody would notice.
    missing = [item.number for item in items if not page_path(item, folder).exists()]
    # The next start of the first step downloads only the missing pages.
    if missing:
        raise DownloadError(f"{len(missing)} pages are missing. Start faa_ac_pages again")

    files: list[PlannedFile] = []  # Grows with every AC
    without = []  # The numbers of the ACs that have no PDF
    # Go through the ACs in the order of the FAA list.
    for item in items:
        addresses = _read_page(item, page_path(item, folder))
        # Each AC gets its own folder, because its changes belong together.
        files += _plan_files(addresses, folder / "files" / item.safe_number)
        # The FAA offers some ACs only on paper or in another format.
        if not addresses:
            without.append(item.number)

    # These ACs cannot be downloaded, so a person must know their numbers.
    if without:
        logger.warning("%d ACs have no PDF: %s", len(without), ", ".join(without))
    return files  # An empty list is refused later by "find_missing"


def _read_page(item: Circular, path: Path) -> list[str]:
    """Check that the page belongs to the AC and return the addresses of its PDF files."""
    # A wrong letter is replaced, so that it cannot stop the reading.
    text = path.read_text(encoding="utf-8", errors="replace")
    found = []  # The file lists of the entries that describe this AC

    # The website can answer with a search result, where each document has a heading.
    # Splitting at the headings keeps the documents apart. A normal page has one entry.
    for entry in text.split("<h2"):
        number = PAGE_NUMBER.search(entry) or HEADING.search(entry)
        # Each result is None if the entry does not have this part.
        day, files = PAGE_DATE.search(entry), PAGE_FILES.search(entry)
        # An entry without these three parts is a menu or another part of the page.
        if number is None or day is None or files is None:
            continue
        # The date is needed too, because an older version can have the same number.
        if (html.unescape(number[1]), day[1]) == (item.number, str(item.day)):
            found.append(files[1])

    # Files of another document must never be saved under this number.
    if not found:
        raise DownloadError(f"{path.name} does not describe AC {item.number}")

    # The FAA lists one AC twice. The files of both entries are kept.
    # "&amp;" in a page means "&". Some short addresses need the name of the website.
    links = [urljoin(WEBSITE, html.unescape(link)) for link in LINK.findall(" ".join(found))]
    # Word files are left out, because the PDF is the official form of an AC.
    pdfs = [link for link in links if urlsplit(link).path.lower().endswith(".pdf")]
    # Some pages have the same link twice. A dictionary keeps it once, in order.
    return list(dict.fromkeys(pdfs))


def _plan_files(addresses: list[str], folder: Path) -> list[PlannedFile]:
    """Give each file of one AC a simple name that no other file of this AC has."""
    files = []  # Grows with every address
    used: set[str] = set()  # In small letters, because Windows sees "A" and "a" as equal
    # The order of the page decides which file keeps the simple name.
    for url in addresses:
        name = unquote(Path(urlsplit(url).path).name)  # "%20" becomes a space
        # Spaces and unusual signs become "_", so no name can leave the folder.
        path = folder / re.sub(r"[^A-Za-z0-9._()-]", "_", name)
        first, count = path, 1  # The simple name is always tried first
        # Two addresses can give the same name. Add "_2", then "_3", until it is free.
        while path.name.lower() in used:
            count += 1
            path = first.with_stem(f"{first.stem}_{count}")  # For example "AC_90-107_2.pdf"
        used.add(path.name.lower())
        files.append(PlannedFile(url=url, path=path))  # The FAA does not give the size
    return files
