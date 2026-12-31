"""List the files of the Civil Aviation Requirements (CARs) of DGCA India."""

import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile
from arip.ingestion.web_page import PageReader, Row, clean

# Messages of this file appear in the log under "arip.ingestion.dgca_cars".
logger = logging.getLogger(__name__)

# The website has one address for its lists. A form says which list is wanted.
WEBSITE = "https://www.dgca.gov.in/digigov-portal/"
LIST_URL = f"{WEBSITE}scan?"  # Gives a list as the answer to a form
FILE_URL = f"{WEBSITE}Upload?flag=iframeAttachView&attachId="  # The code of a file follows

# These fields are the same for every list. The menu of the website sends them as well.
FORM = {
    "baseLocale": "en_US",
    "screenId": "10000001",
    "classification": "",
    "requestType": "ApplicationRH",
    "attachId": "",
    "langType": "1",  # English
    "ruleBookId": "6",  # The Civil Aviation Requirements
}

# In the first list, each section has a link such as "CivilAviationReqContent/6/160/...".
SECTION_LINK = re.compile(r"CivilAviationReqContent/6/(\d+)/")
# The number of a section, for example "SECTION 2 - AIRWORTHINESS".
SECTION_NAME = re.compile(r"SECTION (\d+)\b", re.IGNORECASE)

# A title row such as "SERIES B - ..." stands above the CARs of this series.
SERIES = re.compile(r"SERIES ([A-Z])\b", re.IGNORECASE)

PDF_LINK = "dynamicPdf/"  # The code of the file follows
TEXT_LINK = "dynamicHtml/"  # The text of the CAR is a hidden part of the list page
COLUMNS = 5  # Part, issue, subject, latest amendment and its date


def plan_dgca_cars(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Read the lists of all sections and plan the PDF files.

    A few CARs have no PDF. Their text is inside the saved list page.

    Args:
        downloader: The open connection to the source "dgca".
        folder: The files go into "cars" and the lists into "lists" inside it.

    Returns:
        One PDF file for each CAR that is in force and has a PDF.

    Raises:
        AddressNotAllowedError: If an address is not approved or robots.txt refuses it.
        DownloadError: If a list cannot be downloaded or understood.
    """
    # The time in the name keeps every list. It proves what DGCA offered that day.
    now = f"{datetime.now(UTC):%Y%m%d-%H%M%S}"
    lists = folder / "lists"  # The saved lists stay apart from the CARs

    # The first page starts a session, which the website needs for its forms.
    downloader.fetch(PlannedFile(url=WEBSITE, path=lists / f"home-{now}.html"))
    # These fields ask for the list of all sections.
    top = {
        "actionVal": "viewDynamicRulesReq",
        "attr": "civilAviationRequirements",
        "contentId": "0",
        "serviceName": "",
    }
    # Save the list first, then read it from the disk.
    sections = _read_sections(_get_list(downloader, top, lists / f"sections-{now}.html"))

    files: list[PlannedFile] = []  # Grows with every section
    # Each section has its own list of CARs.
    for number, content in sections.items():
        fields = {
            "actionVal": "viewDynamicRuleContLvl2",
            "attr": "CivilAviationReqContent",
            "contentId": content,
            "serviceName": "fetchRulebookContentDtlsList",
        }
        # The number of the section is easier to understand than the code.
        path = _get_list(downloader, fields, lists / f"section-{number}-{now}.html")
        files += _read_section(path, folder / "cars" / f"section-{number}")
    return files  # An empty list is refused later by "find_missing"


def _get_list(downloader: Downloader, fields: dict[str, str], path: Path) -> Path:
    """Send the form and save the list."""
    downloader.fetch(PlannedFile(url=LIST_URL, path=path, form=FORM | fields))
    return path  # The caller reads the saved file


def _read_sections(path: Path) -> dict[str, str]:
    """Return the number of each section and the code of its list."""
    sections = {}  # The number of a section and its code, for example "2" and "160"
    # Each section is one row with a name and a link.
    for row in _read(path).rows:
        name = SECTION_NAME.search(clean(" ".join(row.cells)))
        # The other links of the page lead to something else.
        links = [found for link in row.links if (found := SECTION_LINK.match(link.address))]
        # The title of the table has neither a name nor a link.
        if name and len(links) == 1:
            sections[name[1]] = links[0][1]

    # Compare with the links in the text, so that no section can be lost.
    expected = set(SECTION_LINK.findall(path.read_text(encoding="utf-8", errors="replace")))
    # An empty page would give no section at all, and that is an error too.
    if not expected or set(sections.values()) != expected:
        raise DownloadError(f"Cannot understand the list of sections in {path.name}")
    return sections  # In the order of the website


def _read_section(path: Path, folder: Path) -> list[PlannedFile]:
    """Plan the PDF files of one section."""
    files = []  # Grows with every row
    names: set[str] = set()  # In small letters, because Windows sees "A" and "a" as equal
    series = ""  # The last title row
    links = texts = 0  # Two counters for the checks at the end

    # Go through the table from the top to the bottom.
    for row in _read(path).rows:
        # A title row has only one column. It is valid until the next title row.
        if len(row.cells) == 1 and (title := SERIES.match(clean(row.cells[0]))):
            series = title[1].upper()
        # A CAR has a link to a PDF or to a hidden text.
        addresses = [link.address for link in row.links]
        texts += addresses.count(TEXT_LINK)
        # Only these files can be downloaded.
        pdfs = [address for address in addresses if address.startswith(PDF_LINK)]
        links += len(pdfs)

        # A revoked CAR is not in force. One of them has the link of another CAR.
        if pdfs and "REVOKED" in clean(row.cells[1]).upper():
            logger.warning("%s: revoked CAR not planned: Series %s", folder.name, series)
            continue
        # Usually one link. The order of the list decides the name.
        for address in pdfs:
            name = _file_name(row, series, path)
            # Two CARs with the same details would get one name, and one would be lost.
            if name.lower() in names:
                raise DownloadError(f"Two CARs have the name {name} in {path.name}")
            names.add(name.lower())
            files.append(
                PlannedFile(
                    url=FILE_URL + address.removeprefix(PDF_LINK),
                    path=folder / name,
                    signature=b"%PDF-",  # The website can send an error page instead
                )
            )

    # Compare with the links in the text, so that no CAR can be lost.
    if links == 0 or links != path.read_text(encoding="utf-8", errors="replace").count(PDF_LINK):
        raise DownloadError(f"Not every CAR was found in {path.name}")
    # The parser needs to know that these CARs are not among the PDF files.
    if texts:
        logger.info("%s: %d CARs have their text in %s", folder.name, texts, path.name)
    return files  # In the order of the list


def _file_name(row: Row, series: str, path: Path) -> str:
    """Build a name from the details of the list, because the website gives no name."""
    # A cell can have line breaks, and a name must not have any.
    cells = [clean(cell) for cell in row.cells]
    # Without a series and all columns, the name would describe the wrong CAR.
    if not series or len(cells) != COLUMNS:
        raise DownloadError(f"Cannot understand the row {cells} in {path.name}")
    # The subject "_" is left out, because it can be very long.
    part, issue, _, amendment, day = cells
    # The amendment is included, so that a changed CAR gets a new name and is downloaded.
    details = [f"Series-{series}", part, issue, amendment, day]
    # Spaces and unusual signs become "-", so no name can leave the folder.
    simple = [re.sub(r"[^A-Za-z0-9.]+", "-", text).strip("-.")[:40] for text in details]
    # Some CARs have no amendment, so empty details are left out.
    return "_".join(text for text in simple if text) + ".pdf"


def _read(path: Path) -> PageReader:
    """Collect the links and rows of a saved list."""
    # The reader collects them while it goes through the text.
    reader = PageReader()
    # A wrong letter is replaced, so that it cannot stop the reading.
    reader.feed(path.read_text(encoding="utf-8", errors="replace"))
    return reader  # Its lists are complete now
