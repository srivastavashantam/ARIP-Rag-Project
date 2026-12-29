"""List the files of the FAA regulations (Title 14 of the CFR) on GovInfo."""

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from arip.core.exceptions import DownloadError
from arip.ingestion.downloader import Downloader, PlannedFile

# GovInfo describes here which files exist, how large they are and when they changed.
LIST_URL = "https://www.govinfo.gov/bulkdata/json/ECFR/title-14"
FILE_NAME = "ECFR-title14.xml"  # All FAA regulations in one file


# The names after "alias" are the names that GovInfo uses.
class _ListedFile(BaseModel):
    """One file in the GovInfo list."""

    name: str = Field(alias="justFileName")  # For example "ECFR-title14.xml"
    url: str = Field(alias="link")  # The address for the download
    size_bytes: int = Field(alias="size")  # Shows whether the download is complete
    changed: str = Field(alias="formattedLastModifiedTime")  # For example "14-Dec-2026 22:21"


# The list has only one field that is needed here.
class _FileList(BaseModel):
    """The answer of GovInfo."""

    files: list[_ListedFile]  # The regulations and a ZIP file with pictures


def plan_faa_regulations(downloader: Downloader, folder: Path) -> list[PlannedFile]:
    """Ask GovInfo for the newest version. Only the small list is downloaded.

    Args:
        downloader: The open connection to the source "ecfr".
        folder: Where the regulations belong. The list goes into "lists" inside it.

    Returns:
        One file, because GovInfo offers all regulations together.

    Raises:
        AddressNotAllowedError: If the address is not approved or robots.txt refuses it.
        DownloadError: If the list cannot be downloaded or understood.
    """
    # The time in the name keeps every list. It proves what GovInfo offered that day.
    now = datetime.now(UTC)
    # A folder of its own keeps the small lists apart from the regulations.
    list_path = folder / "lists" / f"title-14-{now:%Y%m%d-%H%M%S}.json"
    # Without "accept", GovInfo sends a web page instead of the list.
    downloader.fetch(PlannedFile(url=LIST_URL, path=list_path, accept="application/json"))
    listed = _find_file(list_path)  # Name, address, size and date

    # GovInfo always uses the same name, so the date is added to keep old versions.
    # It is the date of the file. It is not the date on which a rule changed.
    path = folder / f"ECFR-title14-{_file_date(listed):%Y-%m-%d-%H%M}.xml"
    # The size from the list shows later whether the download is complete.
    return [PlannedFile(url=listed.url, path=path, size_bytes=listed.size_bytes)]


def _find_file(list_path: Path) -> _ListedFile:
    """Find the regulations in the saved GovInfo list."""
    # pydantic checks that all needed fields exist and have the right type.
    try:
        files = _FileList.model_validate_json(list_path.read_bytes()).files
    except ValidationError as error:
        # GovInfo changed the format, so a person must look at it.
        raise DownloadError(f"Cannot understand the GovInfo list {list_path.name}") from error

    # The list also has a ZIP file with pictures, so the name is compared.
    for file in files:
        if file.name == FILE_NAME:
            return file  # Each name exists only once

    # Without this error, a missing file would look like "nothing to do".
    raise DownloadError(f"{FILE_NAME} is not in the GovInfo list {list_path.name}")


def _file_date(file: _ListedFile) -> datetime:
    """Read the date on which GovInfo changed the file."""
    # The month is an English short name, for example "14-Dec-2026 22:21".
    try:
        return datetime.strptime(file.changed, "%d-%b-%Y %H:%M").replace(tzinfo=UTC)
    except ValueError as error:
        # A date is never guessed.
        raise DownloadError(f"Unknown date in the GovInfo list: {file.changed}") from error
