"""Download files from the approved sources, slowly and safely."""

import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

import httpx
from pydantic import BaseModel, ConfigDict

from arip.core.exceptions import AddressNotAllowedError, AripError, DownloadError
from arip.ingestion.robots import RobotsRules
from arip.ingestion.sources import Source, check_address

# Messages of this file appear in the log under "arip.ingestion.downloader".
logger = logging.getLogger(__name__)

# A general name. It must never contain personal or project details.
USER_AGENT = "regulation-downloader/1.0"

TIMEOUT_SECONDS = 60.0  # The longest wait for an answer or for the next part of a file
MAX_ATTEMPTS = 3  # The first request and two repeats
MAX_REDIRECTS = 5  # Stops a website that sends the program in a circle
MAX_FILE_BYTES = 300_000_000  # The largest file in the audit has about 129 MB

# The website is busy or has a short problem, so trying again can help.
# Other errors, such as 403 (refused) and 404 (not found), are never repeated.
TEMPORARY_STATUS = frozenset({429, 500, 502, 503, 504})

# Not found, or removed: the website has no robots.txt and therefore no rules.
NO_ROBOTS_STATUS = frozenset({404, 410})

# The list of all downloads. It stands in the same folder as the files.
RECORD_FILE = "downloads.jsonl"


# Each source creates a list of these, so the number of files is known before the start.
class PlannedFile(BaseModel):
    """One file that shall be downloaded.

    Attributes:
        url: The address of the file.
        path: Where to save it. Missing folders are created.
        size_bytes: The size in the source list, or None if the list has no size.
        accept: The wanted format, for example "application/json". Some websites offer
            one address in several formats.
        form: The fields of a web form. None means a normal request.
        signature: Bytes that must stand at the start of the file, for example b"%PDF-".
    """

    model_config = ConfigDict(frozen=True)  # The plan cannot change during the download

    url: str  # Checked before the request, not here
    path: Path  # An existing file is never replaced
    size_bytes: int | None = None  # A different size means that the file is not complete
    accept: str = "*/*"  # Any format
    form: dict[str, str] | None = None  # Some websites give a list only after a form
    signature: bytes = b""  # Finds an error page that was sent instead of the file


# This record is kept with the file, so that its origin can always be proved.
class DownloadedFile(BaseModel):
    """The proof of one download: what was saved, from where and when.

    Attributes:
        url: The address that was requested.
        final_url: The address that sent the file, after any redirects.
        path: The place of the saved file.
        sha256: The fingerprint. One changed byte gives another fingerprint.
        size_bytes: The size of the saved file.
        retrieved_at: The time of the download, in UTC.
    """

    model_config = ConfigDict(frozen=True)  # A proof must not change after the download

    # Where the file came from.
    url: str  # The address that ARIP asked for
    final_url: str  # Different from url if the website moved the file

    # What was saved, and where.
    path: Path  # The saved file on this computer
    sha256: str  # Shows later whether the file was changed
    size_bytes: int  # Counted while saving, not taken from the website

    # When it was saved. A rule can change later, so the date matters.
    retrieved_at: datetime


# Used only inside this file. The "_" at the start of a name means "private".
class _TemporaryError(Exception):
    """A problem that can disappear when the request is repeated."""


# A class is used because the connection, the time of the last request and the rules of
# each website must be remembered between two files.
class Downloader:
    """Download the files of one source, one request at a time.

    Example:
        >>> with Downloader(SOURCES["faa_ac"]) as downloader:
        ...     downloader.fetch(PlannedFile(url=url, path=Path("data/raw/faa_ac/1.pdf")))
    """

    def __init__(self, source: Source, transport: httpx.BaseTransport | None = None) -> None:
        """Prepare the connection.

        Args:
            source: The approved source.
            transport: Only for tests: gives prepared answers without the internet.
        """
        self._source = source  # Gives the approved websites and the pause
        self._last_request: float | None = None  # None means: no request was sent yet
        self._robots: dict[str, RobotsRules] = {}  # Website -> its rules

        # One client keeps the connection open, so the next file starts faster.
        # Redirects are followed in _open, because each one must be checked.
        self._client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            transport=transport,  # None means: use the real internet
        )

    def __enter__(self) -> Self:
        """Start a "with" block."""
        return self  # This is the name after "as" in "with ... as downloader"

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection, also after an error."""
        # The error details are not used here, so an error continues to the caller.
        self._client.close()

    def fetch(
        self, plan: PlannedFile, on_bytes: Callable[[int], None] | None = None
    ) -> DownloadedFile:
        """Download one file and save it unchanged.

        Args:
            plan: The address, the place and, if known, the size of the file.
            on_bytes: Called with the number of saved bytes, for a progress bar.

        Returns:
            The details of the saved file.

        Raises:
            AddressNotAllowedError: If the address or a redirect is not approved, or
                robots.txt refuses it.
            DownloadError: If the file already exists, cannot be downloaded or has a
                wrong size, or robots.txt cannot be read.
        """
        logger.info("Download started: %s", plan.url)

        # This function reports the result. The work itself is in _try_several_times.
        try:
            file = self._try_several_times(plan, on_bytes)
        # An ARIP error already has a clear message, so it only needs a log line.
        except AripError as error:
            logger.error("Download failed: %s", error)
            raise  # The same error continues to the caller
        # HTTPError: broken data. InvalidURL: an address that httpx cannot read.
        # OSError: a full disk or a missing permission.
        except (httpx.HTTPError, httpx.InvalidURL, OSError) as error:
            logger.error("Download failed: %s: %s", plan.url, error)
            # Callers then handle one kind of error. "from error" keeps the real reason.
            raise DownloadError(f"Cannot download or save {plan.url}: {error}") from error

        # Only a complete file reaches this line.
        logger.info("Download finished: %s (%d bytes)", plan.path.name, file.size_bytes)
        return file  # The proof of this download

    def _try_several_times(
        self, plan: PlannedFile, on_bytes: Callable[[int], None] | None
    ) -> DownloadedFile:
        """Repeat the download after a short problem, with a longer wait each time."""
        # An original is never replaced, because an older version can still be needed.
        if plan.path.exists():
            raise DownloadError(f"File already exists: {plan.path}")

        # Try up to three times. The first success ends the loop.
        for attempt in range(1, MAX_ATTEMPTS + 1):
            # A success leaves the function here.
            try:
                return self._open_and_save(plan, on_bytes)
            # TransportError covers a lost connection and an answer that takes too long.
            except (_TemporaryError, httpx.TransportError) as error:
                logger.warning("Attempt %d of %d failed: %s", attempt, MAX_ATTEMPTS, error)
                # After the last attempt, stop. "from error" keeps the real reason.
                if attempt == MAX_ATTEMPTS:
                    raise DownloadError(
                        f"No success after {attempt} attempts: {plan.url}"
                    ) from error
                time.sleep(5 * attempt)  # Wait 5 seconds, then 10 seconds

        # This line can never run. It tells the type checker that nothing is missing.
        raise AssertionError("The loop always returns or raises")

    def _open_and_save(
        self, plan: PlannedFile, on_bytes: Callable[[int], None] | None
    ) -> DownloadedFile:
        """Open the file and save it."""
        # The connection is closed at the end of this block, also after an error.
        with self._open(plan.url, accept=plan.accept, form=plan.form) as response:
            # Any other answer than 200 (OK) is final. An error page is never saved.
            if response.status_code != httpx.codes.OK:
                raise DownloadError(f"HTTP {response.status_code}: {response.url}")

            # The answer is the file itself: save it and return its proof.
            sha256, size = _save(response, plan, on_bytes)
            file = DownloadedFile(
                url=plan.url,
                final_url=str(response.url),  # The address after all redirects
                path=plan.path,
                sha256=sha256,
                size_bytes=size,
                retrieved_at=datetime.now(UTC),  # UTC is the same in every country
            )
            _write_record(file)  # The proof must still exist after the program ends
            return file

    # contextmanager makes this function usable in a "with" block.
    @contextmanager
    def _open(
        self,
        url: str,
        *,
        accept: str = "*/*",
        form: dict[str, str] | None = None,
        check_robots: bool = True,
    ) -> Iterator[httpx.Response]:
        """Follow the redirects and give the final answer of the website.

        Args:
            url: The first address.
            accept: The wanted format.
            form: The fields of a web form, or None for a normal request.
            check_robots: False only for robots.txt itself, which is always open.
        """
        address = url  # Changes when the website sends the program to another address

        # One round for the first address, and one for each redirect.
        for _ in range(MAX_REDIRECTS + 1):
            # All checks come before the request, so a wrong address is never contacted.
            check_address(self._source, address)
            # Reading robots.txt must not start another reading of robots.txt.
            if check_robots:
                self._check_robots(address)
            self._wait_for_turn()

            # A form is sent with "POST", and a normal request uses "GET".
            method = "GET" if form is None else "POST"
            # "stream" opens the answer without loading the whole file into the memory.
            with self._client.stream(
                method, address, headers={"Accept": accept}, data=form
            ) as response:
                # The website names a new address: go back to the start of the loop.
                if response.next_request is not None:
                    # The fields of a form must not go to an address that nobody planned.
                    if form is not None:
                        raise DownloadError(f"The form was sent to another address: {url}")
                    # The next round checks this address before it is opened.
                    address = str(response.next_request.url)
                    continue

                # A short problem: _try_several_times waits and tries again.
                if response.status_code in TEMPORARY_STATUS:
                    raise _TemporaryError(f"HTTP {response.status_code}: {address}")

                yield response  # The "with" block of the caller runs here
                return  # The caller is finished, so the loop must not continue

        # The loop ended without a final answer.
        raise DownloadError(f"More than {MAX_REDIRECTS} redirects: {url}")

    def _check_robots(self, address: str) -> None:
        """Stop if the website does not want programs to open this address."""
        # httpx cleans an address before sending it: "/a/../search" becomes "/search".
        # The rules must be compared with the address that is really sent.
        sent = httpx.URL(address)
        website = sent.netloc.decode("ascii")  # For example "www.faa.gov"

        # Read the rules once for each website. A failure is not remembered.
        if website not in self._robots:
            self._robots[website] = self._read_robots(website)

        reason = self._robots[website].refusal(str(sent))  # None means: open
        # Every other answer explains the refusal, so it goes into the error message.
        if reason is not None:
            # No request was sent to this address.
            raise AddressNotAllowedError(f"{reason}: {address}")

    def _read_robots(self, website: str) -> RobotsRules:
        """Get the rules of one website. Unclear rules stop the download."""
        url = f"https://{website}/robots.txt"  # The standard allows only this place

        # The same way as for a file: approved websites, pause and redirects.
        with self._open(url, check_robots=False) as response:
            # The website has no such file, so it has no rules for programs.
            if response.status_code in NO_ROBOTS_STATUS:
                logger.info("No robots.txt on %s (HTTP %d)", website, response.status_code)
                return RobotsRules("")  # An empty text means: no rules

            # For example 403. The rules are unknown, so nothing may be opened.
            if response.status_code != httpx.codes.OK:
                raise DownloadError(f"Cannot read robots.txt: HTTP {response.status_code}: {url}")

            # A wrong letter in a comment must not hide the rules, so it is replaced.
            text = response.read().decode("utf-8", errors="replace")

        # Some websites send a normal page instead of the rules. It starts with "<".
        if text.lstrip("\ufeff \t\r\n").startswith("<"):
            raise DownloadError(f"robots.txt is a web page, not a list of rules: {url}")

        # The log then proves that the rules were read before the files.
        logger.info("robots.txt read: %s", website)
        return RobotsRules(text)  # _check_robots remembers these rules

    def _wait_for_turn(self) -> None:
        """Keep the pause of the source between two requests."""
        # The first request does not need to wait.
        if self._last_request is not None:
            # monotonic() is a clock that never jumps, even if the computer time changes.
            passed = time.monotonic() - self._last_request
            # Wait only for the time that is left. max() prevents a negative number.
            time.sleep(max(0.0, self._source.pause_seconds - passed))

        # Remember this moment for the next request.
        self._last_request = time.monotonic()


def _save(
    response: httpx.Response, plan: PlannedFile, on_bytes: Callable[[int], None] | None
) -> tuple[str, int]:
    """Save the answer in small parts and return its fingerprint and size."""
    target = plan.path  # The final place of the file
    # Create the folder, and its parents, if they are missing.
    target.parent.mkdir(parents=True, exist_ok=True)

    # The ".part" name shows that the file is not complete yet.
    part = target.with_name(target.name + ".part")

    # Both values grow with every part that arrives.
    fingerprint = hashlib.sha256()
    size = 0  # In bytes

    # "finally" below cleans up in every case, also after an error.
    try:
        with part.open("wb") as file:
            # Small parts keep a large PDF out of the memory.
            for block in response.iter_bytes():
                size += len(block)
                # Stop early, so that a wrong file cannot fill the disk.
                if size > MAX_FILE_BYTES:
                    raise DownloadError(
                        f"File is larger than {MAX_FILE_BYTES} bytes: {target.name}"
                    )

                # The same bytes go into the fingerprint and into the file.
                fingerprint.update(block)
                file.write(block)
                # A progress bar is optional.
                if on_bytes is not None:
                    on_bytes(size)

        # An empty file has no rule in it, so it counts as a failure.
        if size == 0:
            raise DownloadError(f"File is empty: {target.name}")

        # Some lists give the size. A different one means that something is missing.
        if plan.size_bytes not in (None, size):
            raise DownloadError(
                f"{target.name} has {size} bytes, but the list says {plan.size_bytes}"
            )

        # Some websites answer "200 OK" and send an error page instead of the file.
        with part.open("rb") as file:
            # A few other bytes before the signature are allowed, as PDF readers do it.
            if plan.signature not in file.read(1024):
                raise DownloadError(f"{target.name} is not the expected kind of file")

        part.rename(target)  # Only a complete file gets the real name
    finally:
        part.unlink(missing_ok=True)  # Removes the rest of a failed download

    # hexdigest() gives the fingerprint as 64 letters and digits.
    return fingerprint.hexdigest(), size


def _write_record(file: DownloadedFile) -> None:
    """Add one line about a saved file to the list of downloads."""
    # Only the file name is written, so the folder can be moved to another computer.
    record = file.model_dump(mode="json") | {"path": file.path.name}

    # A full disk can stop the writing. The caller changes the error to a DownloadError.
    try:
        # "a" adds a line at the end, so the older lines never change.
        with file.path.with_name(RECORD_FILE).open("a", encoding="utf-8") as records:
            records.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        # A file without a proof must not stay, because it would look complete.
        file.path.unlink(missing_ok=True)
        raise  # The same error continues to "fetch"
