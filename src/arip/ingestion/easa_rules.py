"""List the files of the EASA Easy Access Rules."""

import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile

# The links on the pages are short, so the name of the website is added to them.
WEBSITE = "https://www.easa.europa.eu"
LIBRARY = f"{WEBSITE}/en/document-library/easy-access-rules"  # The start of both page addresses

# The two rule books that ARIP needs. Each one has its own page with the current files.
PAGES = (
    "easy-access-rules-air-operations",  # How an airline operates its aircraft
    "easy-access-rules-continuing-airworthiness",  # How aircraft are maintained
)

# ARIP reads the ZIP file with the XML. The PDF is needed to check the extracted text.
WANTED_ENDINGS = [".pdf", ".zip"]

# Only simple names are accepted. A name such as "../x.pdf" could leave the folder.
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(pdf|zip)")

# EASA writes the size next to the type: "application/pdf; length=27057775".
SIZE = re.compile(r"length=(\d+)")


# HTMLParser reads the page and calls handle_starttag for every tag.
class _LinkReader(HTMLParser):
    """Collect the download links of one page."""

    def __init__(self) -> None:
        """Start with an empty list."""
        super().__init__()
        self.links: list[dict[str, str]] = []  # The details of each download link

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Keep a link if it leads to a file."""
        # A detail without a value is None. An empty text is easier to compare.
        details = {name: value or "" for name, value in attrs}
        # All files of EASA have an address of this form.
        if tag == "a" and details.get("href", "").startswith("/en/downloads/"):
            self.links.append(details)


def plan_easa_rules(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Read the EASA pages and list the current files. Only the pages are downloaded.

    Args:
        downloader: The open connection to the source "easa".
        folder: The files go into "rules" and the pages into "lists" inside it.

    Returns:
        One PDF and one ZIP file for each rule book.

    Raises:
        AddressNotAllowedError: If an address is not approved or robots.txt refuses it.
        DownloadError: If a page cannot be downloaded or understood.
    """
    files = []  # Grows with every page
    # The time in the name keeps every page. It proves what EASA offered that day.
    now = datetime.now(UTC)

    # Each page describes one rule book.
    for page in PAGES:
        path = folder / "lists" / f"{page}-{now:%Y%m%d-%H%M%S}.html"
        downloader.fetch(PlannedFile(url=f"{LIBRARY}/{page}", path=path))
        files += _read_page(path, folder / "rules")
    return files  # The files of all rule books


def _read_page(page: Path, folder: Path) -> list[PlannedFile]:
    """Find the PDF and the ZIP file on a saved page."""
    # The reader collects the links while it goes through the text.
    reader = _LinkReader()
    reader.feed(page.read_text(encoding="utf-8", errors="replace"))

    # Change each link into a planned file.
    files = []
    for link in reader.links:
        name = link.get("title", "")  # The file name, which has the date of the version
        size = SIZE.search(link.get("type", ""))
        # Without a safe name and a size, the download could not be checked.
        if not SAFE_NAME.fullmatch(name) or size is None:
            raise DownloadError(f"Cannot understand the link {link['href']} on {page.name}")
        # A new version has a new name, so the older files stay.
        files.append(
            PlannedFile(url=WEBSITE + link["href"], path=folder / name, size_bytes=int(size[1]))
        )

    # A missing or additional file means that EASA changed the page.
    endings = sorted(file.path.suffix for file in files)
    # Stop here, because a wrong plan would look like a complete one.
    if endings != WANTED_ENDINGS:
        # The message shows what was found instead.
        raise DownloadError(f"Expected one PDF and one ZIP on {page.name}, found {endings}")
    return files  # Exactly two files
