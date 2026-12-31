"""Tests for the downloader. They use prepared answers and never the internet."""

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from arip.core.exceptions import AddressNotAllowedError, DownloadError
from arip.ingestion.downloader import (
    MAX_ATTEMPTS,
    MAX_REDIRECTS,
    DownloadedFile,
    Downloader,
    PlannedFile,
)
from arip.ingestion.sources import SOURCES

# An address of an approved website. No request really goes there.
URL = "https://www.faa.gov/file.pdf"


# Takes the place of the internet and remembers every request.
class FakeWebsite:
    """Give the prepared answers one after another, and repeat the last one.

    robots.txt has its own answer, so that a test only sees the requests for files.
    """

    def __init__(
        self, *answers: httpx.Response | Exception, robots: httpx.Response | None = None
    ) -> None:
        """Keep the answers in the order in which they will be sent."""
        # 404 means that the website has no rules. Most tests do not need any.
        self.robots = robots or httpx.Response(404)
        self.robots_requests: list[str] = []  # Every robots.txt that was asked for
        self.answers = list(answers)  # A list, because used answers are removed from it
        self.requests: list[str] = []  # Every address that was asked for

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request. httpx calls this instead of using the internet."""
        # robots.txt is kept apart from the files.
        if request.url.path == "/robots.txt":
            self.robots_requests.append(str(request.url))
            return self.robots  # Always the same rules

        self.requests.append(str(request.url))
        # The last answer stays in the list, so it can be used again and again.
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        # A prepared error acts like a lost connection.
        if isinstance(answer, Exception):
            raise answer
        return answer  # A normal answer of the website


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Replace the clock, so that no test really waits. Return the asked waiting times."""
    times: list[float] = []  # In seconds, in the order of the waits
    # sleep() only writes the time into the list. The clock stands still at 0.
    clock = SimpleNamespace(sleep=times.append, monotonic=lambda: 0.0)
    monkeypatch.setattr("arip.ingestion.downloader.time", clock)
    return times  # A test can read this list through its "waits" argument


def fetch(website: FakeWebsite, target: Path) -> DownloadedFile:
    """Download URL from the fake website."""
    # The transport is the part of httpx that normally talks to the internet.
    with Downloader(SOURCES["faa_ac"], httpx.MockTransport(website)) as downloader:
        return downloader.fetch(PlannedFile(url=URL, path=target))


def broken_answer() -> Iterator[bytes]:
    """Send the first part of a file, then lose the connection."""
    yield b"first part"
    raise httpx.ReadError("Connection lost")  # The same error as with a real network


def test_file_is_saved_unchanged(tmp_path: Path) -> None:
    """The saved bytes, the fingerprint and the size belong to the sent file."""
    # These bytes are not normal text, so a change of the encoding would be found.
    content = b"%PDF-1.7 \x00\xff\r\n"
    target = tmp_path / "new folder" / "file.pdf"  # The folder does not exist yet

    # 200 means "OK": the website sends the file at once.
    file = fetch(FakeWebsite(httpx.Response(200, content=content)), target)

    # The file on the disk is the same as the file that was sent.
    assert target.read_bytes() == content
    # The proof describes this file. The fingerprint is calculated here a second time.
    assert file.sha256 == hashlib.sha256(content).hexdigest()
    assert file.size_bytes == len(content)
    assert file.path == target
    assert file.url == file.final_url == URL


def test_busy_website_is_asked_again(tmp_path: Path, waits: list[float]) -> None:
    """Two short problems are followed by a success, with longer and longer waits."""
    website = FakeWebsite(
        httpx.Response(503),  # The website is busy
        httpx.ReadTimeout("Too slow"),  # The answer takes too long
        httpx.Response(200, content=b"late"),
    )

    fetch(website, tmp_path / "file.pdf")

    # Two failed attempts and one success.
    assert len(website.requests) == 3
    # The waits between the attempts. The pauses of the source are 1 second.
    assert [seconds for seconds in waits if seconds > 1] == [5, 10]


def test_download_stops_after_the_last_attempt(tmp_path: Path) -> None:
    """A website that stays busy gives a clear error instead of an endless loop."""
    # One prepared answer is repeated, so the website is busy forever.
    website = FakeWebsite(httpx.Response(503))

    # The error must say how often it was tried.
    with pytest.raises(DownloadError, match=f"{MAX_ATTEMPTS} attempts"):
        fetch(website, tmp_path / "file.pdf")

    assert len(website.requests) == MAX_ATTEMPTS


# 403 means "refused" and 404 means "not found". Asking again would not help.
@pytest.mark.parametrize("status", [403, 404])
def test_final_answer_is_not_repeated(tmp_path: Path, status: int) -> None:
    """ARIP respects a refusal: one request, one error and no saved error page."""
    # Many websites send a readable page together with the error.
    website = FakeWebsite(httpx.Response(status, content=b"Error page"))

    # The error names the answer of the website.
    with pytest.raises(DownloadError, match=str(status)):
        fetch(website, tmp_path / "file.pdf")

    assert len(website.requests) == 1
    # The folder is empty, so the error page was not saved as a document.
    assert list(tmp_path.iterdir()) == []


def test_approved_redirect_is_followed(tmp_path: Path) -> None:
    """The proof shows the first address and the address that sent the file."""
    # The website moved the file to another place on the same website.
    website = FakeWebsite(
        httpx.Response(302, headers={"Location": "/new/file.pdf"}),
        httpx.Response(200, content=b"moved"),
    )

    # The caller uses the old address and does not need to know the new one.
    file = fetch(website, tmp_path / "file.pdf")

    # Both addresses are kept, so the origin of the file stays clear.
    assert file.url == URL
    assert file.final_url == "https://www.faa.gov/new/file.pdf"


def test_redirect_to_another_website_is_refused(tmp_path: Path) -> None:
    """The other website never receives a request."""
    # 302 means "moved". "Location" names the new address.
    website = FakeWebsite(httpx.Response(302, headers={"Location": "https://example.com/x"}))

    # The guard of sources.py stops the redirect.
    with pytest.raises(AddressNotAllowedError):
        fetch(website, tmp_path / "file.pdf")

    # Only the first address was asked, not example.com.
    assert website.requests == [URL]


def test_endless_redirect_is_stopped(tmp_path: Path) -> None:
    """A website that sends the program in a circle does not block ARIP."""
    # The new address is the same as the old one.
    website = FakeWebsite(httpx.Response(302, headers={"Location": "/file.pdf"}))

    # Without a limit, this test would never end.
    with pytest.raises(DownloadError, match="redirects"):
        fetch(website, tmp_path / "file.pdf")

    # The first request, and one for each allowed redirect.
    assert len(website.requests) == MAX_REDIRECTS + 1


def test_existing_file_is_never_replaced(tmp_path: Path) -> None:
    """An original stays as it is, and the website is not asked."""
    # The file was saved by an earlier download.
    target = tmp_path / "file.pdf"
    target.write_bytes(b"original")
    # The website now has a different file at the same address.
    website = FakeWebsite(httpx.Response(200, content=b"new"))

    # Replacing the file would lose an older version of a rule.
    with pytest.raises(DownloadError, match="already exists"):
        fetch(website, target)

    assert target.read_bytes() == b"original"
    assert website.requests == []


def test_nothing_is_left_after_a_lost_connection(tmp_path: Path) -> None:
    """Half of a file must never look like a document."""
    # Each attempt needs its own answer, because a stream can be read only once.
    website = FakeWebsite(
        *(httpx.Response(200, content=broken_answer()) for _ in range(MAX_ATTEMPTS))
    )

    # Every attempt loses the connection in the middle of the file.
    with pytest.raises(DownloadError):
        fetch(website, tmp_path / "file.pdf")

    # Neither "file.pdf" nor "file.pdf.part" exists.
    assert list(tmp_path.iterdir()) == []


def test_empty_file_is_refused(tmp_path: Path) -> None:
    """An answer without content is a failure, even with the status 200."""
    # The status says "OK", but there is nothing to read.
    with pytest.raises(DownloadError, match="empty"):
        fetch(FakeWebsite(httpx.Response(200)), tmp_path / "file.pdf")

    assert list(tmp_path.iterdir()) == []


def test_too_large_file_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A wrong file cannot fill the disk."""
    # A limit of 10 bytes keeps the test small.
    monkeypatch.setattr("arip.ingestion.downloader.MAX_FILE_BYTES", 10)

    # 11 bytes are one byte more than the limit.
    with pytest.raises(DownloadError, match="larger"):
        fetch(FakeWebsite(httpx.Response(200, content=b"x" * 11)), tmp_path / "file.pdf")

    assert list(tmp_path.iterdir()) == []


def test_pause_between_two_files(tmp_path: Path, waits: list[float]) -> None:
    """Every request after the first one waits for the pause of the source."""
    # Two files, sent one after the other.
    website = FakeWebsite(httpx.Response(200, content=b"one"), httpx.Response(200, content=b"two"))

    # DGCA is used here, because its pause of 2 seconds differs from the default.
    with Downloader(SOURCES["dgca"], httpx.MockTransport(website)) as downloader:
        downloader.fetch(PlannedFile(url="https://www.dgca.gov.in/1.pdf", path=tmp_path / "1.pdf"))
        assert waits == [2.0]  # robots.txt starts at once, and the file waits
        downloader.fetch(PlannedFile(url="https://www.dgca.gov.in/2.pdf", path=tmp_path / "2.pdf"))

    # The second file needs only one more pause, because the rules are already known.
    assert waits == [2.0, 2.0]


def test_failure_is_written_to_the_log(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A failed file can be found later in the log."""
    # Any final error can be used here. 404 is the simplest one.
    with pytest.raises(DownloadError):
        fetch(FakeWebsite(httpx.Response(404)), tmp_path / "file.pdf")

    # caplog records the messages. One of them must be an ERROR with the address.
    errors = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    assert len(errors) == 1
    assert URL in errors[0]


def test_broken_data_gives_the_arip_error(tmp_path: Path) -> None:
    """Data that cannot be unpacked raises DownloadError, not an error of httpx."""
    # The website says that the data is compressed, but it is not.
    answer = httpx.Response(
        200, headers={"Content-Encoding": "gzip"}, content=iter([b"This is not gzip data"])
    )

    # Code that uses the downloader must handle only ARIP errors.
    with pytest.raises(DownloadError):
        fetch(FakeWebsite(answer), tmp_path / "file.pdf")

    assert list(tmp_path.iterdir()) == []


def test_disk_problem_gives_the_arip_error(tmp_path: Path) -> None:
    """A file that cannot be saved raises DownloadError, not an error of Windows."""
    # A file with the name of the folder prevents the folder from being created.
    blocked = tmp_path / "blocked"
    blocked.write_text("This is a file, not a folder.", encoding="utf-8")

    # A full disk or a missing permission gives the same kind of error (OSError).
    with pytest.raises(DownloadError):
        fetch(FakeWebsite(httpx.Response(200, content=b"data")), blocked / "file.pdf")


def test_closed_address_is_never_opened(tmp_path: Path) -> None:
    """An address that robots.txt refuses gets no request."""
    # The website closes exactly this file.
    rules = httpx.Response(200, text="User-agent: *\nDisallow: /file.pdf")
    # The file exists, so only the rules can stop the download.
    website = FakeWebsite(httpx.Response(200, content=b"data"), robots=rules)

    # The error names the rule, so that the log explains the stop.
    with pytest.raises(AddressNotAllowedError, match="rule: /file.pdf"):
        fetch(website, tmp_path / "file.pdf")

    # Only robots.txt was asked for, not the file.
    assert website.robots_requests == ["https://www.faa.gov/robots.txt"]
    assert website.requests == []


def test_redirect_to_closed_address_is_refused(tmp_path: Path) -> None:
    """A redirect cannot lead around the rules."""
    # The first address is open, but it leads to a closed folder.
    website = FakeWebsite(
        httpx.Response(302, headers={"Location": "/closed/file.pdf"}),
        robots=httpx.Response(200, text="User-agent: *\nDisallow: /closed/"),
    )

    # The check runs again for the new address.
    with pytest.raises(AddressNotAllowedError, match="robots.txt"):
        fetch(website, tmp_path / "file.pdf")

    # The closed address got no request.
    assert website.requests == [URL]


def test_hidden_way_to_closed_address_is_refused(tmp_path: Path) -> None:
    """The rules are compared with the address that is really sent."""
    # httpx changes "/open/../closed/" to "/closed/" before sending.
    website = FakeWebsite(
        httpx.Response(200, content=b"data"),
        robots=httpx.Response(200, text="User-agent: *\nDisallow: /closed/"),
    )

    # This test needs its own address, so it does not use the helper "fetch".
    with Downloader(SOURCES["faa_ac"], httpx.MockTransport(website)) as downloader:
        with pytest.raises(AddressNotAllowedError, match="robots.txt"):
            downloader.fetch(
                PlannedFile(url="https://www.faa.gov/open/../closed/a.pdf", path=tmp_path / "a.pdf")
            )

    assert website.requests == []


def test_robots_file_is_read_once_for_each_website(tmp_path: Path) -> None:
    """Many files of one website need only one look at the rules."""
    # The same content is sent for all three files.
    website = FakeWebsite(httpx.Response(200, content=b"data"))

    # The source "ecfr" has two approved websites.
    with Downloader(SOURCES["ecfr"], httpx.MockTransport(website)) as downloader:
        downloader.fetch(PlannedFile(url="https://www.ecfr.gov/1.xml", path=tmp_path / "1.xml"))
        downloader.fetch(PlannedFile(url="https://www.ecfr.gov/2.xml", path=tmp_path / "2.xml"))
        downloader.fetch(PlannedFile(url="https://www.govinfo.gov/3.xml", path=tmp_path / "3.xml"))

    # Three files, but only two websites.
    assert website.robots_requests == [
        "https://www.ecfr.gov/robots.txt",
        "https://www.govinfo.gov/robots.txt",
    ]


# If the rules are unknown, ARIP must not guess that everything is open.
@pytest.mark.parametrize(
    ("answer", "message", "requests"),
    [
        # A refusal is final, so it is asked only once.
        (httpx.Response(403), "HTTP 403", 1),
        # A busy website is asked again, but the file is never opened without rules.
        (httpx.Response(503), "attempts", MAX_ATTEMPTS),
        # The status is "OK", but the content is a normal web page.
        (httpx.Response(200, text="\n<!DOCTYPE html><html></html>"), "web page", 1),
    ],
)
def test_unknown_rules_stop_the_download(
    tmp_path: Path, answer: httpx.Response, message: str, requests: int
) -> None:
    """Without readable rules, the file is not opened."""
    # The file itself could be downloaded. Only robots.txt has a problem.
    website = FakeWebsite(httpx.Response(200, content=b"data"), robots=answer)

    # The message says what is wrong with robots.txt.
    with pytest.raises(DownloadError, match=message):
        fetch(website, tmp_path / "file.pdf")

    # The rules were asked for, and the file was not.
    assert len(website.robots_requests) == requests
    assert website.requests == []


def test_every_file_gets_one_record(tmp_path: Path) -> None:
    """The proof of each download is saved next to the files."""
    # The same website sends two files.
    website = FakeWebsite(httpx.Response(200, content=b"data"))
    first = fetch(website, tmp_path / "1.pdf")  # Compared with its record below
    fetch(website, tmp_path / "2.pdf")

    # Each line is one record. The second download must not remove the first line.
    lines = (tmp_path / "downloads.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]  # Text -> dictionaries
    assert [record["path"] for record in records] == ["1.pdf", "2.pdf"]
    # The saved values are the values that the program returned.
    assert records[0]["url"] == URL
    assert records[0]["sha256"] == first.sha256


def test_no_file_stays_without_a_record(tmp_path: Path) -> None:
    """A file whose origin cannot be proved is removed."""
    # A folder with the name of the list prevents the writing.
    (tmp_path / "downloads.jsonl").mkdir()

    # The caller gets the normal ARIP error.
    with pytest.raises(DownloadError):
        fetch(FakeWebsite(httpx.Response(200, content=b"data")), tmp_path / "file.pdf")

    assert not (tmp_path / "file.pdf").exists()


def test_file_with_a_wrong_size_is_refused(tmp_path: Path) -> None:
    """A part of a document must never look complete."""
    # The list promises 100 bytes, but the website sends 4.
    plan = PlannedFile(url=URL, path=tmp_path / "file.pdf", size_bytes=100)
    # The status is "OK", so only the size shows the problem.
    website = FakeWebsite(httpx.Response(200, content=b"data"))

    # The error shows both numbers.
    with Downloader(SOURCES["faa_ac"], httpx.MockTransport(website)) as downloader:
        with pytest.raises(DownloadError, match="4 bytes.*100"):
            downloader.fetch(plan)

    # Neither the file nor a record exists.
    assert list(tmp_path.iterdir()) == []


def test_saved_bytes_are_reported(tmp_path: Path) -> None:
    """A progress bar learns how much of the file has arrived."""
    seen: list[int] = []  # Every reported number
    website = FakeWebsite(httpx.Response(200, content=iter([b"abc", b"de"])))

    # The list takes the place of a progress bar.
    with Downloader(SOURCES["faa_ac"], httpx.MockTransport(website)) as downloader:
        downloader.fetch(PlannedFile(url=URL, path=tmp_path / "file.pdf"), seen.append)

    # The numbers grow. The last one is the size of the file.
    assert seen == [3, 5]


def test_form_is_sent_with_its_fields(tmp_path: Path) -> None:
    """Some websites give a list only after a form."""
    seen: list[tuple[str, bytes]] = []  # The method and the content of each request

    def website(request: httpx.Request) -> httpx.Response:
        """Remember the request and send a list."""
        # robots.txt is always a normal request, so it is not remembered.
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        seen.append((request.method, request.content))
        return httpx.Response(200, content=b"list")  # The list

    # The second value has a space, which has to be changed for the transfer.
    plan = PlannedFile(url=URL, path=tmp_path / "list.html", form={"part": "6", "name": "a b"})
    # The transport replaces the internet.
    with Downloader(SOURCES["faa_ac"], httpx.MockTransport(website)) as downloader:
        downloader.fetch(plan)
    # "POST" is the method of a form. A space becomes "+".
    assert seen == [("POST", b"part=6&name=a+b")]


def test_form_is_not_sent_to_another_address(tmp_path: Path) -> None:
    """A redirect after a form stops the download, even on an approved website."""
    # The website wants to send the form to a login page.
    website = FakeWebsite(httpx.Response(302, headers={"Location": "/login"}))
    plan = PlannedFile(url=URL, path=tmp_path / "list.html", form={"part": "6"})  # A short form

    # Only the planned address was asked.
    with (
        Downloader(SOURCES["faa_ac"], httpx.MockTransport(website)) as downloader,
        pytest.raises(DownloadError, match="another address"),
    ):
        downloader.fetch(plan)
    assert website.requests == [URL]


def test_error_page_is_not_saved_as_a_pdf(tmp_path: Path) -> None:
    """A website can answer "200 OK" and send an error page instead of the file."""
    website = FakeWebsite(
        httpx.Response(200, content=b"<html>Session expired</html>"),
        httpx.Response(200, content=b"\n%PDF-1.4 text"),  # One byte before it is allowed
    )
    # Every PDF starts with these five signs.
    plan = PlannedFile(url=URL, path=tmp_path / "file.pdf", signature=b"%PDF-")

    # The transport replaces the internet.
    with Downloader(SOURCES["faa_ac"], httpx.MockTransport(website)) as downloader:
        # The first answer is refused, and nothing is left in the folder.
        with pytest.raises(DownloadError, match="not the expected kind"):
            downloader.fetch(plan)
        assert list(tmp_path.iterdir()) == []

        # The second answer is a real PDF.
        downloader.fetch(plan)
    assert plan.path.exists()
